"""Cache of the reported side of the four named shadows."""

from __future__ import annotations

import copy
from typing import Any

from .const import SHADOW_NAMES


def deep_merge(target: dict[str, Any], patch: dict[str, Any]) -> None:
    """Merge ``patch`` into ``target`` in place (nested dicts merge)."""
    for key, value in patch.items():
        current = target.get(key)
        if isinstance(value, dict) and isinstance(current, dict):
            deep_merge(current, value)
        else:
            target[key] = copy.deepcopy(value)


def parse_shadow_topic(topic: str) -> tuple[str, str] | None:
    """Return ``(shadow_name, "get/accepted" | "update/accepted")`` or ``None``."""
    parts = topic.split("/")
    if len(parts) < 3 or "shadow" not in parts:
        return None
    suffix = "/".join(parts[-2:])
    name = parts[-3]
    if name not in SHADOW_NAMES or suffix not in ("get/accepted", "update/accepted"):
        return None
    return name, suffix


class ShadowState:
    """Holds the ``state.reported`` dict of each shadow."""

    def __init__(self) -> None:
        self.shadows: dict[str, dict[str, Any]] = {}

    @property
    def complete(self) -> bool:
        """True once every shadow has been received."""
        return all(name in self.shadows for name in SHADOW_NAMES)

    def get(self, name: str) -> dict[str, Any]:
        return self.shadows.get(name, {})

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """A deep copy of everything cached."""
        return copy.deepcopy(self.shadows)

    def apply(self, topic: str, payload: Any) -> str | None:
        """Apply one MQTT message; return the shadow name it changed, if any.

        ``get/accepted`` replaces the shadow, ``update/accepted`` deep-merges
        its (partial) ``state.reported``. Anything else, including echoes of
        our own ``desired`` updates, is ignored.
        """
        parsed = parse_shadow_topic(topic)
        if parsed is None or not isinstance(payload, dict):
            return None
        name, suffix = parsed
        state = payload.get("state")
        reported = state.get("reported") if isinstance(state, dict) else None
        if not isinstance(reported, dict):
            return None
        if suffix == "get/accepted":
            self.shadows[name] = copy.deepcopy(reported)
        else:
            deep_merge(self.shadows.setdefault(name, {}), reported)
        return name
