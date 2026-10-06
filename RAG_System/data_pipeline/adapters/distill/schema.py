"""ComponentDoc JSON schema and dataclass (§4).

The LLM returns structured JSON (wrapped in a ```json fence); this module parses
it into dataclass objects. The format contract is guaranteed by the docs_template
rendering, so the LLM only has to "extract facts + fill in semantics".

Main contract: one file is the unit of a call, and a single call returns a
`components` array:
{
  "components": [
    {
      "name": "FilterChipBar",
      "kind": "builder",
      "description": "...",
      "import_path": "@ohos.movieapp.FilterChipBar",
      "attributes": [{"name","type","required","default","description"}],
      "events":     [{"name","signature","description"}],
      "enums":      [{"name","values":[{"value","description"}]}],
      "interfaces": [{"name","fields":[{"name","type","required","default","description"}]}],
      "example": "..."
    }
  ]
}
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

# kind values (§4): builder / component / custom_dialog / element (HTML custom element) / unknown
KINDS = ("builder", "component", "custom_dialog", "element", "react", "unknown")


@dataclass
class Attribute:
    name: str
    type: str = ""
    required: bool = False
    default: str = ""
    description: str = ""


@dataclass
class Event:
    name: str
    signature: str = ""
    description: str = ""


@dataclass
class EnumValue:
    value: str
    description: str = ""


@dataclass
class ComponentEnum:
    name: str
    values: list[EnumValue] = field(default_factory=list)
    description: str = ""


@dataclass
class InterfaceField:
    name: str
    type: str = ""
    required: bool = False
    default: str = ""
    description: str = ""


@dataclass
class ComponentInterface:
    name: str
    fields: list[InterfaceField] = field(default_factory=list)
    description: str = ""


@dataclass
class ComponentDoc:
    name: str
    kind: str = "unknown"
    description: str = ""
    import_path: str = ""
    attributes: list[Attribute] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    enums: list[ComponentEnum] = field(default_factory=list)
    interfaces: list[ComponentInterface] = field(default_factory=list)
    example: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _strip_fence(text: str) -> str:
    """Strip the ```json fence (the LLM usually wraps the payload).

    Returned unchanged when there is no fence.
    """
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        return m.group(1).strip()
    return t


def _as_str(v, default: str = "") -> str:
    if v is None:
        return default
    return str(v).strip()


def _as_bool(v) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "1", "是", "必填")
    return bool(v)


def _as_list(v) -> list:
    if isinstance(v, list):
        return v
    if v is None:
        return []
    return [v]


def parse_component_doc_json(text: str) -> list[ComponentDoc]:
    """Parse LLM output into a list of ComponentDoc.

    Raises ValueError on failure (the caller retries per AGENT_DISTILL_PARSE_RETRY).
    Only structural/type cleanup happens here; source anchoring is the validator's job.
    """
    t = _strip_fence(text)
    data = json.loads(t)  # ValueError is caught by the caller
    if isinstance(data, dict):
        comps = data.get("components") or []
    elif isinstance(data, list):
        comps = data
    else:
        raise ValueError(f"JSON 顶层不是对象或数组: {type(data).__name__}")
    if not isinstance(comps, list):
        raise ValueError(f"components 不是数组: {type(comps).__name__}")

    out: list[ComponentDoc] = []
    for raw in comps:
        if not isinstance(raw, dict):
            continue
        name = _as_str(raw.get("name"))
        if not name:
            continue
        kind = _as_str(raw.get("kind"), "unknown")
        if kind not in KINDS:
            kind = "unknown"
        comp = ComponentDoc(
            name=name,
            kind=kind,
            description=_as_str(raw.get("description")),
            import_path=_as_str(raw.get("import_path")),
            example=_as_str(raw.get("example")),
        )
        for a in _as_list(raw.get("attributes")):
            if not isinstance(a, dict):
                continue
            an = _as_str(a.get("name"))
            if not an:
                continue
            comp.attributes.append(Attribute(
                name=an,
                type=_as_str(a.get("type")),
                required=_as_bool(a.get("required")),
                default=_as_str(a.get("default")),
                description=_as_str(a.get("description")),
            ))
        for e in _as_list(raw.get("events")):
            if not isinstance(e, dict):
                continue
            en = _as_str(e.get("name"))
            if not en:
                continue
            comp.events.append(Event(
                name=en,
                signature=_as_str(e.get("signature")),
                description=_as_str(e.get("description")),
            ))
        for en in _as_list(raw.get("enums")):
            if not isinstance(en, dict):
                continue
            en_name = _as_str(en.get("name"))
            if not en_name:
                continue
            values = []
            for v in _as_list(en.get("values")):
                if isinstance(v, dict) and _as_str(v.get("value")):
                    values.append(EnumValue(
                        value=_as_str(v.get("value")),
                        description=_as_str(v.get("description")),
                    ))
            comp.enums.append(ComponentEnum(
                name=en_name,
                values=values,
                description=_as_str(en.get("description")),
            ))
        for it in _as_list(raw.get("interfaces")):
            if not isinstance(it, dict):
                continue
            it_name = _as_str(it.get("name"))
            if not it_name:
                continue
            fields = []
            for f in _as_list(it.get("fields")):
                if isinstance(f, dict) and _as_str(f.get("name")):
                    fields.append(InterfaceField(
                        name=_as_str(f.get("name")),
                        type=_as_str(f.get("type")),
                        required=_as_bool(f.get("required")),
                        default=_as_str(f.get("default")),
                        description=_as_str(f.get("description")),
                    ))
            comp.interfaces.append(ComponentInterface(
                name=it_name,
                fields=fields,
                description=_as_str(it.get("description")),
            ))
        out.append(comp)
    if not out:
        raise ValueError("components 数组为空或全部缺 name")
    return out