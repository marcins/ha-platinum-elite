"""Cache of the reported side of the four named shadows."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from .const import SHADOW_NAMES
from .exceptions import InvalidShadow, StaleShadow

Validator = Callable[[str, dict[str, Any]], None]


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
        # Shadows that have had a full document (get/accepted). A partial
        # update alone can create an entry that lacks most of the shadow.
        self._full: set[str] = set()
        # Newest AWS shadow version seen per shadow in this connection.
        self._versions: dict[str, int] = {}

    @property
    def complete(self) -> bool:
        """True once every shadow has been received as a full document."""
        return self._full.issuperset(SHADOW_NAMES)

    def reset_versions(self) -> None:
        """Forget versions, e.g. on reconnect, so a recreated shadow (whose
        version starts again) is accepted."""
        self._versions.clear()

    def get(self, name: str) -> dict[str, Any]:
        return self.shadows.get(name, {})

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """A deep copy of everything cached."""
        return copy.deepcopy(self.shadows)

    def apply(
        self, topic: str, payload: Any, validate: Validator | None = None
    ) -> str | None:
        """Apply one MQTT message; return the shadow name it changed, if any.

        ``get/accepted`` replaces the shadow, ``update/accepted`` deep-merges
        its (partial) ``state.reported``. Anything else, including echoes of
        our own ``desired`` updates, is ignored.

        With ``validate``, the resulting document is checked before it is
        stored; if the check raises, the cache is left unchanged and
        ``InvalidShadow`` is raised.

        AWS numbers every shadow document. An update no newer than the
        newest version seen is dropped, since it arrived out of order. A
        full document older than that raises ``StaleShadow``; one at the
        same version is accepted, as it can repair a cache built from
        partial updates. Messages without a version are applied as before.
        """
        parsed = parse_shadow_topic(topic)
        if parsed is None or not isinstance(payload, dict):
            return None
        name, suffix = parsed
        version = payload.get("version")
        if not isinstance(version, int) or isinstance(version, bool):
            version = None
        latest = self._versions.get(name)
        if version is not None and latest is not None:
            if suffix == "get/accepted" and version < latest:
                raise StaleShadow(name)
            if suffix == "update/accepted" and version <= latest:
                return None
        state = payload.get("state")
        reported = state.get("reported") if isinstance(state, dict) else None
        if not isinstance(reported, dict):
            # Our own desired-only echoes still move the version on.
            self._note_version(name, version)
            return None
        if suffix == "get/accepted":
            candidate = copy.deepcopy(reported)
        else:
            candidate = copy.deepcopy(self.shadows.get(name, {}))
            deep_merge(candidate, reported)
        if validate is not None:
            try:
                validate(name, candidate)
            except (TypeError, ValueError, KeyError, AttributeError) as err:
                raise InvalidShadow(name) from err
        self.shadows[name] = candidate
        self._note_version(name, version)
        if suffix == "get/accepted":
            self._full.add(name)
        return name

    def _note_version(self, name: str, version: int | None) -> None:
        if version is not None and version > self._versions.get(name, -1):
            self._versions[name] = version
