"""Deterministic state hashing for duplicate UI state detection."""

import hashlib
import json

from core.domain.discovery import DiscoveredControl


def compute_state_hash(
    *,
    route_path: str,
    title: str,
    controls: list[DiscoveredControl],
    dialogs_open: list[str],
    text_excerpt: str = "",
) -> str:
    """Compute a stable SHA-256 hash representing structural application state.

    Ignores volatile pixel positions and ephemeral IDs while capturing route,
    visible interactive control signatures, open dialogs, and normalized text.
    """
    control_sigs = sorted(
        f"{c.kind.value}|{c.role}|{c.name}|{c.tag}|{c.disabled}|{c.checked}"
        for c in controls
        if c.visible
    )
    payload = {
        "route": route_path or "/",
        "title": title.strip(),
        "dialogs": sorted(dialogs_open),
        "controls": control_sigs,
        "text_head": " ".join(text_excerpt.split())[:240],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]
