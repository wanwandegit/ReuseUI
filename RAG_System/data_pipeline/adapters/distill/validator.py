"""Strict source-anchoring validation (paper §5, the reliability backbone).

Every fact-type name the LLM proposes (component name, attribute, event, type) must
resolve to a matching token in the source; a type name must have a declaration. Names
that cannot be anchored are dropped or retried. Semantic descriptions and example text
are not validated, and are marked as [inferred].

Only fact-type fields are validated. kind, description, *.description, default and
required pass through unchanged.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from .languages import LanguageProfile
from .schema import ComponentDoc

log = logging.getLogger(__name__)


def _m(name: str, pattern: str) -> re.Pattern:
    """Replace {n} in pattern with the regex-escaped name."""
    return re.compile(pattern.replace("{n}", re.escape(name)))


def _any_match(source: str, name: str, patterns) -> bool:
    for p in patterns or ():
        if _m(name, p).search(source):
            return True
    return False


@dataclass
class ValidationResult:
    """Validation outcome for one component (drop lists plus the [inferred] audit trail)."""

    component: ComponentDoc
    ok: bool = True
    component_anchored: bool = True
    dropped_attributes: list = field(default_factory=list)
    dropped_events: list = field(default_factory=list)
    dropped_enums: list = field(default_factory=list)
    dropped_interfaces: list = field(default_factory=list)
    inferred: list = field(default_factory=list)  # [inferred] audit (stored in .distill-cache)
    example_dropped: bool = False
    attr_total: int = 0
    retry_needed: bool = False

    @property
    def attr_drop_ratio(self) -> float:
        return (len(self.dropped_attributes) / self.attr_total) if self.attr_total else 0.0


# A colon followed by a type (capitalized type name or type keyword) marks a parameter
# declaration such as `(index: number)`, not an attribute reference.
_TYPE_FOLLOW = r"(?:[A-Z][A-Za-z0-9_.<>:\[\]]*|number|string|boolean|void|any|unknown|never|undefined|null)\b"


def _example_valid(comp: ComponentDoc, source: str, profile: LanguageProfile) -> bool:
    """Check that an example is well formed: brackets pair up, and every referenced
    identifier belongs to the validated set (with a source-anchoring fallback).

    A referenced identifier is an object-literal key or a call-argument key of the form
    `key: value`:
    - parameter declarations are excluded (`key: Type`, a colon followed by a type, e.g.
      a callback `(index: number) => {}`);
    - URL schemes are excluded (`resource://`, `https://` and similar, where `key:` is
      followed by `//`), so they are not misread as references.
    The legal set is the union of component name, attributes, events, interface names,
    interface fields and enum names. A name outside that set is still accepted when its
    token can be anchored in the source (an inline object field or a sibling component's
    attribute in the same file); it is dropped as out of range only when the source lacks
    it too, which guards against hallucinated references.
    """
    ex = comp.example
    # Bracket pairing (brackets inside string literals are skipped)
    stack = []
    quote: str | None = None
    pairs = {")": "(", "]": "[", "}": "{"}
    i = 0
    while i < len(ex):
        ch = ex[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ("'", '"', "`"):
            quote = ch
        elif ch in "([{":
            stack.append(ch)
        elif ch in ")]}":
            if not stack or stack[-1] != pairs[ch]:
                return False
            stack.pop()
        i += 1
    if stack:
        return False

    valid = {comp.name}
    valid |= {a.name for a in comp.attributes}
    valid |= {e.name for e in comp.events}
    valid |= {it.name for it in comp.interfaces}
    for it in comp.interfaces:
        valid |= {f.name for f in it.fields}
    valid |= {en.name for en in comp.enums}
    valid |= {v.value for en in comp.enums for v in en.values}

    # Match the `key: XXX` form; when XXX is a type, this is a parameter declaration and
    # is skipped. `\s*` must sit inside the lookahead: in the main pattern it would
    # backtrack and leave the space for the zero-width lookahead, so `index: number`
    # would not be read as a declaration and callback parameters would be dropped.
    # URL schemes (`resource://` ...) are excluded as well: a `key:` immediately followed
    # by `//` is not an attribute reference.
    refs = set(re.findall(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(?!\s*(?:"
        + _TYPE_FOLLOW + r"|//))", ex,
    ))

    out_of_set = refs - valid
    if not out_of_set:
        return True
    # Source-anchoring fallback: an out-of-set name that really exists in the source
    # (inline object field / sibling component attribute) is accepted.
    for name in out_of_set:
        if not _any_match(source, name, profile.attr_patterns):
            return False
    return True


def validate_component(
    comp: ComponentDoc,
    source: str,
    profile: LanguageProfile,
    drop_threshold: float = 0.3,
) -> ValidationResult:
    """Validate one component against the source. Returns a result; never raises.

    drop_threshold: when the dropped-attribute ratio reaches it, retry_needed is set so
    the caller can retry once with the failure list injected.
    """
    res = ValidationResult(component=comp)

    # 1) Component-name anchoring: if it fails, drop the whole component (§5, §12)
    if not _any_match(source, comp.name, profile.component_patterns):
        res.component_anchored = False
        res.ok = False
        log.error("[distill-validate] 组件 %s 锚不到源码声明，丢弃", comp.name)
        return res

    # 2) Attribute-name anchoring (an empty type is marked unknown)
    kept_attrs = []
    for a in comp.attributes:
        if not a.name:
            continue
        if _any_match(source, a.name, profile.attr_patterns):
            if not a.type:
                a.type = "unknown"
            kept_attrs.append(a)
        else:
            res.dropped_attributes.append(a.name)
            log.warning("[distill-validate] 属性 %s 锚不到源码，丢弃", a.name)
    comp.attributes = kept_attrs
    res.attr_total = len(kept_attrs) + len(res.dropped_attributes)

    # 3) Event-name anchoring
    kept_evs = []
    for e in comp.events:
        if not e.name:
            continue
        if _any_match(source, e.name, profile.event_patterns):
            kept_evs.append(e)
        else:
            res.dropped_events.append(e.name)
            log.warning("[distill-validate] 事件 %s 锚不到源码，丢弃", e.name)
    comp.events = kept_evs

    # 4) Enum / interface type-name anchoring (a declaration is required)
    kept_enums = []
    for en in comp.enums:
        if _any_match(source, en.name, profile.type_patterns):
            kept_enums.append(en)
        else:
            res.dropped_enums.append(en.name)
            log.warning("[distill-validate] 枚举 %s 锚不到源码声明，丢弃", en.name)
    comp.enums = kept_enums

    kept_ifaces = []
    for it in comp.interfaces:
        if not _any_match(source, it.name, profile.type_patterns):
            res.dropped_interfaces.append(it.name)
            log.warning("[distill-validate] 接口 %s 锚不到源码声明，丢弃", it.name)
            continue
        kept_fields = []
        for f in it.fields:
            if not f.name:
                continue
            if _any_match(source, f.name, profile.attr_patterns):
                if not f.type:
                    f.type = "unknown"
                kept_fields.append(f)
            else:
                log.warning("[distill-validate] 接口 %s 字段 %s 锚不到源码，丢弃", it.name, f.name)
        it.fields = kept_fields
        kept_ifaces.append(it)
    comp.interfaces = kept_ifaces

    # 5) Example check: referenced attributes must be in the validated set (with the
    # source-anchoring fallback) and brackets must pair up; otherwise drop the example
    if comp.example:
        if not _example_valid(comp, source, profile):
            res.example_dropped = True
            comp.example = ""
            log.warning("[distill-validate] %s example 引用越界或括号不配对，整段丢弃", comp.name)

    # 6) [inferred] audit: semantic fields are not validated, only recorded
    if comp.description:
        res.inferred.append("description")
    for a in comp.attributes:
        if a.default:
            res.inferred.append(f"attributes.{a.name}.default")
    for it in comp.interfaces:
        if it.description:
            res.inferred.append(f"interfaces.{it.name}.description")
    if comp.example:
        res.inferred.append("example")

    # 7) Retry decision: an attribute drop ratio at or above the threshold retries the
    # whole component once (§5, §12)
    if res.attr_drop_ratio >= drop_threshold:
        res.retry_needed = True
    return res