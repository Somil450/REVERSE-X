"""Deterministic synthetic test data generation for discovered UI controls."""

from core.domain.discovery import ControlKind, DiscoveredControl


def generate_synthetic_value(control: DiscoveredControl, *, variant: int = 0) -> str | float | bool:
    """Generate valid synthetic input data respecting control type, constraints, and bounds."""
    kind = control.kind
    name_hint = f"{control.name} {control.placeholder or ''} {control.attributes.get('name', '')}"
    hint = name_hint.lower()
    input_type = (control.input_type or "").lower()

    if kind == ControlKind.SWITCH or kind == ControlKind.CHECKBOX:
        return not bool(control.checked)

    if kind == ControlKind.RADIO:
        return True

    if kind == ControlKind.DROPDOWN:
        if control.options:
            idx = variant % len(control.options)
            # Prefer a non-empty option if available
            non_empty = [o for o in control.options if o.strip()]
            pool = non_empty or control.options
            return pool[idx % len(pool)]
        return "default"

    if kind == ControlKind.SLIDER or input_type == "number":
        low = control.min_value if control.min_value is not None else 1.0
        high = control.max_value if control.max_value is not None else 10.0
        step = control.step_value if control.step_value and control.step_value > 0 else 1.0
        if variant % 3 == 0:
            raw = low + ((high - low) / 2.0)
        elif variant % 3 == 1:
            raw = low
        else:
            raw = high
        snapped = round(round((raw - low) / step) * step + low, 4)
        clamped = max(low, min(high, snapped))
        return int(clamped) if float(clamped).is_integer() else clamped

    if input_type == "email" or "email" in hint:
        return f"testuser{variant + 1}@example.test"
    if input_type == "password" or "password" in hint:
        return "SyntheticPass!2026"
    if input_type == "date" or "date" in hint:
        return "2026-12-15"
    if input_type == "tel" or "phone" in hint:
        return "5550101234"
    if input_type == "url" or "url" in hint:
        return "https://example.test/item"
    if any(k in hint for k in ("qty", "quantity", "count", "amount", "price", "limit")):
        return str(variant + 2)
    if any(k in hint for k in ("coupon", "promo", "code")):
        return ["SAVE10", "WELCOME", "VIP20"][variant % 3]
    if "search" in hint or input_type == "search":
        return "widget"
    return f"synthetic_{control.attributes.get('name') or 'value'}_{variant + 1}"
