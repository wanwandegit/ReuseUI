"""ResolvedComponent: the final contract of component matching.

Assembles the matching hits (kg_component / kg_lib / slot_assignment / confidence) into a
single "component plus slot mapping" object for generation to consume, so generation no
longer has to guess whether a given text is a given prop. It is deliberately kept separate
from ComponentEvidence (page observations) and ComponentManifest (component knowledge), so
each layer carries one responsibility.

This module depends only on the generic fields of a node dict and the slot_assignment
dict, and does not import processor, which avoids a circular dependency. Pure data plus an
assembly function, no LLM.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ResolvedComponent:
    """The final result of one component match: component, slots and an evidence summary.

    status is MATCHED, AMBIGUOUS or NO_COMPONENT; only MATCHED is produced today, the other
    two are reserved for a later stage.
    """

    component: str = ""                    # library component name (for example VvUserCard)
    lib: str = ""                          # library namespace (custom:vcl)
    component_id: str = ""                 # f"{lib}/{component}"
    confidence: float = 0.0                # component-level confidence from slot_assignment
    slot_assignment: Optional[dict] = None  # the SlotAssignment.to_dict() form
    evidence: dict = field(default_factory=dict)  # evidence summary (reason, identity, ...)
    status: str = "MATCHED"

    def to_dict(self) -> dict[str, object]:
        return {
            "component_id": self.component_id or (f"{self.lib or 'custom:unknown'}/{self.component}" if self.component else ""),
            "component": self.component,
            "lib": self.lib,
            "confidence": round(self.confidence, 3),
            "slot_assignment": self.slot_assignment,
            "evidence": self.evidence,
            "status": self.status,
        }

    @classmethod
    def from_match_node(
        cls,
        node: dict,
        *,
        lib: str = "",
        reason: str = "",
        identity_summary: str = "",
    ) -> "ResolvedComponent":
        """Assemble from a tagged_tree hit node (kg_component/kg_lib/slot_assignment).

        node must already carry kg_component / kg_lib / slot_assignment (in dict form),
        written by _match_components. identity_summary is optional (present in
        decision_debug, used for auditing).
        """
        comp = node.get("kg_component") or ""
        lib = lib or node.get("kg_lib") or ""
        slot = node.get("slot_assignment")
        conf = 0.0
        if isinstance(slot, dict):
            try:
                conf = float(slot.get("component_confidence") or 0.0)
            except (TypeError, ValueError):
                conf = 0.0
        ev: dict[str, object] = {}
        if reason:
            ev["reason"] = reason
        if identity_summary:
            ev["identity"] = identity_summary
        return cls(
            component=comp,
            lib=lib,
            component_id=f"{lib}/{comp}" if lib else comp,
            confidence=conf,
            slot_assignment=slot,
            evidence=ev,
        )
