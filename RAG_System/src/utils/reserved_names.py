"""ArkUI base-class reserved member names: a deterministic guard against naming conflicts in custom component libraries.

Background
----------
A @Component struct inherits the ArkUI base class CustomComponent (then
CommonAttribute, then CommonMethod<T>). If a custom component library's struct
declares a member whose name matches a base-class member (such as onClick,
enabled, width or backgroundColor), the compiler reports:

    10505001 ArkTS Compiler Error
    Property 'onClick' in type 'XxxAdapter' is not assignable to the same
    property in base type 'CustomComponent'.

The LLM repair pass often misjudges this error (treating "onClick" as a legal
property) and spins through several rounds without fixing it. This module provides
one deterministic scheme shared by three call sites:
  1. RESERVED_MEMBERS           the full set of base-class member names (for detection);
  2. rename_member()            a deterministic rename target (kept consistent across layers);
  3. sanitize_struct_members()  rewrites only member declarations inside a struct body and
                                the this.<name> references to them.

Data source
-----------
Extracted from the ets/component/common.d.ts shipped with the DevEco SDK (API 23):
  - the CommonMethod<T> class body (`declare class CommonMethod<T>`, about 203 members);
  - the CustomComponent / CustomComponentV2 / BaseCustomComponent class bodies (about 23 members).
New members may appear across versions; if a future SDK adds a reserved name, append it to
RESERVED_MEMBERS.
"""

from __future__ import annotations

import re

# ── reserved-name handling (CommonMethod + CustomComponent) ─────
# Note: these are method and lifecycle names, not @Prop-style data properties; the ArkUI base
# class has no data properties, so only these method names can produce a signature conflict.
RESERVED_MEMBERS: frozenset[str] = frozenset({
    # CommonMethod<T> (universal attribute and event methods)
    "accessibilityActionOptions", "accessibilityChecked", "accessibilityDefaultFocus",
    "accessibilityDescription", "accessibilityFocusDrawLevel", "accessibilityGroup",
    "accessibilityLevel", "accessibilityNextFocusId", "accessibilityRole",
    "accessibilityScrollTriggerable", "accessibilitySelected", "accessibilityStateDescription",
    "accessibilityText", "accessibilityTextHint", "accessibilityUseSamePage",
    "accessibilityVirtualNode", "align", "alignRules", "alignSelf", "allowDrop",
    "allowForceDark", "animation", "aspectRatio", "attributeModifier", "backdropBlur",
    "background", "backgroundBlurStyle", "backgroundBrightness", "backgroundColor",
    "backgroundEffect", "backgroundFilter", "backgroundImage", "backgroundImagePosition",
    "backgroundImageResizable", "backgroundImageSize", "bindContentCover", "bindContextMenu",
    "bindContextMenuWithResponse", "bindMenu", "bindPopup", "bindSheet", "bindTips",
    "blendMode", "blur", "border", "borderColor", "borderImage", "borderRadius",
    "borderStyle", "borderWidth", "brightness", "chainMode", "chainWeight", "clickEffect",
    "clip", "clipShape", "colorBlend", "compositingFilter", "constraintSize", "contrast",
    "customProperty", "defaultFocus", "direction", "displayPriority", "draggable",
    "dragPreview", "dragPreviewOptions", "drawModifier", "enabled", "expandSafeArea",
    "flexBasis", "flexGrow", "flexShrink", "focusable", "focusBox", "focusOnTouch",
    "focusScopeId", "focusScopePriority", "foregroundBlurStyle", "foregroundColor",
    "foregroundEffect", "foregroundFilter", "freeze", "geometryTransition", "gesture",
    "gestureModifier", "grayscale", "gridOffset", "gridSpan", "groupDefaultFocus",
    "height", "hitTestBehavior", "hoverEffect", "hueRotate", "id", "ignoreLayoutSafeArea",
    "invert", "key", "keyboardShortcut", "layoutGravity", "layoutWeight", "lightUpEffect",
    "linearGradient", "linearGradientBlur", "margin", "markAnchor", "mask", "maskShape",
    "materialFilter", "monopolizeEvents", "motionBlur", "motionPath", "mouseResponseRegion",
    "nextFocus", "obscured", "offset", "onAccessibilityActionIntercept",
    "onAccessibilityFocus", "onAccessibilityHover", "onAccessibilityHoverTransparent",
    "onAppear", "onAreaChange", "onAttach", "onAxisEvent", "onBlur", "onChildTouchTest",
    "onClick", "onDetach", "onDigitalCrown", "onDisAppear", "onDragEnd", "onDragEnter",
    "onDragLeave", "onDragMove", "onDragSpringLoading", "onDragStart", "onDrop",
    "onFocus", "onFocusAxisEvent", "onGestureJudgeBegin", "onGestureRecognizerJudgeBegin",
    "onHover", "onHoverMove", "onKeyEvent", "onKeyEventDispatch", "onKeyPreIme",
    "onMouse", "onPreDrag", "onSizeChange", "onTouch", "onTouchIntercept",
    "onTouchTestDone", "onVisibleAreaApproximateChange", "onVisibleAreaChange",
    "opacity", "outline", "outlineColor", "outlineRadius", "outlineStyle", "outlineWidth",
    "overlay", "padding", "parallelGesture", "pixelRound", "pixelStretchEffect",
    "position", "priorityGesture", "radialGradient", "renderFit", "renderGroup",
    "responseRegion", "responseRegionList", "restoreId", "reuse", "reuseId", "rotate",
    "safeAreaPadding", "saturate", "scale", "sepia", "shadow", "sharedTransition",
    "shouldBuiltInRecognizerParallelWith", "size", "sphericalEffect", "stateStyles",
    "sweepGradient", "systemBarEffect", "tabIndex", "tabStop", "toolbar", "touchable",
    "transform", "transform3D", "transition", "translate", "useEffect",
    "useShadowBatching", "useSizeType", "visibility", "visualEffect", "width", "zIndex",
    # CustomComponent / BaseCustomComponent / CustomComponentV2 (lifecycle and built-in methods)
    "aboutToAppear", "aboutToDisappear", "aboutToRecycle", "aboutToReuse", "build",
    "getDialogController", "getUIContext", "getUniqueId", "onBackPress", "onDidBuild",
    "onFormRecover", "onFormRecycle", "onLayout", "onMeasure", "onMeasureSize",
    "onPageHide", "onPageShow", "onPlaceChildren", "onWillApplyTheme", "pageTransition",
    "queryNavDestinationInfo", "queryNavigationInfo", "queryRouterPageInfo",
})

# ── rename targets with existing library conventions ────
# Prefer names already used by the component library itself or by ArkUI, so the renamed API stays intuitive.
RESERVED_MEMBER_RENAMES: dict[str, str] = {
    "onClick": "onPress",          # matches the event prop convention of the inner visual components
    "enabled": "switchEnabled",    # matches the prop convention of VvMineSettingItem
    "backgroundColor": "bgColor",  # matches the existing convention of the compile-repair rule layer
}


def is_reserved(name: str) -> bool:
    """Return whether a member name conflicts with the ArkUI base class."""
    return name in RESERVED_MEMBERS


def rename_member(name: str) -> str:
    """Return a deterministic rename target; a non-reserved name is returned unchanged.

    Rules:
    - a mapping exists -> use its value (onClick to onPress, and so on);
    - an on<Event> callback (such as onFocus or onAppear) -> append the Callback suffix;
    - otherwise (an attribute-style name such as width, id or an unmapped enabled) -> append the Value suffix.
    """
    if name not in RESERVED_MEMBERS:
        return name
    if name in RESERVED_MEMBER_RENAMES:
        return RESERVED_MEMBER_RENAMES[name]
    if len(name) > 2 and name.startswith("on") and name[2].isupper():
        return name + "Callback"
    return name + "Value"


def deconflict_rename(names: list[str]) -> dict[str, str]:
    """Compute a conflict-free rename mapping for a group of member names (reserved names change, others stay).

    The target name is rename_member(old), but it must avoid:
      - member names in the same group that are not renamed (such as an existing onPress, widthValue
        or switchEnabled);
      - names already assigned to another reserved name (rename_member is one-to-one, so this
        cannot happen in theory, but the check is a safety net).
    On a clash, append a numeric suffix (onPress, onPress2, onPress3, ...) so the result is unique
    and deterministic.
    """
    taken: set[str] = {n for n in names if not is_reserved(n)}
    plan: dict[str, str] = {}
    for old in sorted(n for n in set(names) if is_reserved(n)):
        base = rename_member(old)
        new = base
        i = 2
        while new in taken or new in plan.values():
            new = f"{base}{i}"
            i += 1
        plan[old] = new
        taken.add(new)
    return plan


# Matches a declaration line of "optional decorator chain + member name + colon":
#   onClick: () => void ...
#   @Prop width: number = 0
#   @State @Watch('x') enabled: boolean
# It does not match a chained method call such as .onClick( (the name is preceded by '.').
_MEMBER_DECL_TPL = r"^\s*((?:(?:@\w+(?:\s*\([^)]*\))?)\s*)*){name}\s*:"

# Extract member declaration names (including any decorator prefix) so deconflict can count taken names.
_MEMBER_NAME_RE = re.compile(
    r"^\s*(?:(?:@\w+(?:\s*\([^)]*\))?)\s*)*([A-Za-z_]\w*)\s*:",
    re.MULTILINE,
)

# Capture the struct name (@Component, @CustomDialog and export struct all match)
_STRUCT_RE = re.compile(r"\bstruct\s+([A-Za-z_]\w*)\s*\{")
_OPEN_RE = re.compile(r"\{|\}|'|\"|`")


def _match_brace(code: str, open_idx: int) -> int:
    """Find the '}' matching the '{' at open_idx (skipping string literals); return -1 on failure."""
    depth = 0
    quote: str | None = None
    i = open_idx
    n = len(code)
    while i < n:
        ch = code[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ("'", '"', "`"):
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _struct_body_spans(code: str) -> list[tuple[int, int]]:
    """Return the (open_brace, close_brace) span of each `struct X { ... }`."""
    spans: list[tuple[int, int]] = []
    i = 0
    while True:
        m = _STRUCT_RE.search(code, i)
        if not m:
            break
        open_idx = code.find("{", m.start())
        if open_idx == -1:
            i = m.end()
            continue
        close_idx = _match_brace(code, open_idx)
        if close_idx == -1:
            i = m.end()
            continue
        spans.append((open_idx, close_idx + 1))  # includes both '{' and '}'
        i = close_idx + 1
    return spans


def _rewrite_segment(seg: str) -> str:
    """Rewrite base-class-name member declarations inside a struct body plus the this.<name> references.

    Rename targets come from deconflict_rename, which keeps them from clashing with ordinary
    members already present in the same struct (such as an existing onPress, widthValue or
    switchEnabled).
    """
    out = seg
    # Collect every member declaration name in this struct (nesting does not occur: member
    # declarations are all at the struct top level, and locals or parameters in build() never
    # appear as "name at line start followed by a colon"; even an occasional hit is conservative).
    member_names = [m.group(1) for m in _MEMBER_NAME_RE.finditer(seg)]
    plan = deconflict_rename(member_names)
    for old, new in plan.items():
        if old not in out:
            continue
        out = re.sub(
            _MEMBER_DECL_TPL.format(name=re.escape(old)),
            rf"\g<1>{new}:",
            out,
            flags=re.MULTILINE,
        )
        # The word boundary \b prevents a prefix from over-matching: this.build must not hit
        # this.buildingImage, and this.background must not hit this.backgroundColorValue.
        out = re.sub(rf"this\.{re.escape(old)}\b", f"this.{new}", out)
    return out


def sanitize_struct_members(code: str) -> str:
    """Rewrite reserved names only inside struct bodies (leaving @Builder function parameters and .onClick( calls alone).

    Only member declarations and this.<member> references change; chained calls such as
    .width() and .onClick() are untouched.
    """
    spans = _struct_body_spans(code)
    if not spans:
        return code
    parts: list[str] = []
    last = 0
    for start, end in spans:
        parts.append(code[last:start])
        parts.append(_rewrite_segment(code[start:end]))
        last = end
    parts.append(code[last:])
    return "".join(parts)
