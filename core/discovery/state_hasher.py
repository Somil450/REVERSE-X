"""Deterministic state hashing for duplicate UI state detection."""

import hashlib
import json

from core.domain.discovery import DiscoveredControl, DiscoveredForm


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


def compute_dom_structure_hash(
    *,
    structure_tokens: list[str],
    controls: list[DiscoveredControl],
    forms: list[DiscoveredForm] | None = None,
) -> str:
    """Compute a layout/component skeleton hash invariant to URLs and dynamic item text.

    Used to detect duplicate templates, infinite pagination loops, and soft-404 clones.
    """
    ctrl_skeleton = sorted(
        f"{c.kind.value}|{c.tag}|{c.role}|{c.attributes.get('zone', '')}"
        for c in controls
        if c.visible
    )
    form_skeleton = sorted(f"{f.method}|{len(f.field_ids)}" for f in (forms or []))
    payload = {
        "skeleton": structure_tokens[:120],
        "controls": ctrl_skeleton,
        "forms": form_skeleton,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]
