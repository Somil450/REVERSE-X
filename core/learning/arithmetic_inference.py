"""Generalized Decimal arithmetic and rounding convention inference engine."""

from dataclasses import dataclass
from decimal import (
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Decimal,
    InvalidOperation,
)
from typing import Any

_MODE_ALIASES: dict[str, str] = {
    "round_2dp": "round_half_even",
    "half_even": "round_half_even",
    "round_half_even": "round_half_even",
    "bankers": "round_half_even",
    "half_up": "round_half_up",
    "round_half_up": "round_half_up",
    "half_up_2dp": "round_half_up",
    "floor": "floor",
    "floor_2dp": "floor",
    "ceil": "ceiling",
    "ceiling": "ceiling",
    "ceil_2dp": "ceiling",
    "ceiling_2dp": "ceiling",
    "truncate": "truncate",
    "trunc": "truncate",
    "truncate_2dp": "truncate",
}

_DECIMAL_MODES: dict[str, str] = {
    "round_half_even": ROUND_HALF_EVEN,
    "round_half_up": ROUND_HALF_UP,
    "floor": ROUND_FLOOR,
    "ceiling": ROUND_CEILING,
    "truncate": ROUND_DOWN,
}

CANONICAL_ROUNDING_MODES: tuple[str, ...] = (
    "round_half_even",
    "round_half_up",
    "floor",
    "ceiling",
    "truncate",
)


def normalize_rounding_mode(mode: str | None) -> str:
    """Normalize rounding mode aliases to canonical identifiers."""
    if not mode:
        return "round_half_even"
    cleaned = str(mode).strip().lower()
    return _MODE_ALIASES.get(cleaned, "round_half_even")


def to_decimal(value: float | int | str | Decimal) -> Decimal:
    """Convert numeric input safely into exact base-10 Decimal."""
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return Decimal("0")


def quantize_decimal(
    value: float | int | str | Decimal,
    mode: str = "round_half_even",
    precision: int = 2,
) -> Decimal:
    """Quantize a value with Decimal using canonical rounding semantics and precision."""
    canon = normalize_rounding_mode(mode)
    dec_mode = _DECIMAL_MODES[canon]
    prec = max(0, min(6, int(precision)))
    quantum = Decimal("1") if prec == 0 else Decimal(f"1e-{prec}")
    return to_decimal(value).quantize(quantum, rounding=dec_mode)


def apply_rounding(
    value: float | int | str | Decimal,
    mode: str = "round_half_even",
    precision: int = 2,
) -> float:
    """Apply canonical Decimal rounding and return float for JSON API parity."""
    return float(quantize_decimal(value, mode=mode, precision=precision))


@dataclass(frozen=True)
class ArithmeticHypothesis:
    """Candidate arithmetic rounding & precision model."""

    rounding_mode: str
    precision: int


@dataclass
class ArithmeticInferenceResult:
    """Result of arithmetic inference over observed pricing/fee data."""

    surviving_modes: list[ArithmeticHypothesis]
    inferred_mode: str
    inferred_precision: int
    is_ambiguous: bool
    distinguishing_probes: list[float]


def _decimal_places_observed(val: float | int | str) -> int:
    d = to_decimal(val).normalize()
    exp = d.as_tuple().exponent
    if isinstance(exp, int) and exp < 0:
        return -exp
    return 0


class ArithmeticInferenceEngine:
    """Infers Decimal rounding conventions, precisions, and distinguishing arithmetic probes."""

    def __init__(
        self,
        *,
        candidate_modes: tuple[str, ...] = CANONICAL_ROUNDING_MODES,
        candidate_precisions: tuple[int, ...] = (0, 1, 2, 3),
        tolerance: float = 1e-6,
    ) -> None:
        self._modes = candidate_modes
        self._precisions = candidate_precisions
        self._tol = tolerance

    def evaluate_observations(
        self,
        *,
        rate_observations: list[tuple[float, float, float]],
        default_precision: int = 2,
    ) -> ArithmeticInferenceResult:
        """Filter rounding/precision hypotheses consistent with `(x, rate, observed_y)` samples."""
        if not rate_observations:
            default = ArithmeticHypothesis("round_half_even", default_precision)
            return ArithmeticInferenceResult(
                surviving_modes=[default],
                inferred_mode=default.rounding_mode,
                inferred_precision=default.precision,
                is_ambiguous=True,
                distinguishing_probes=[],
            )

        observed_dp = max((_decimal_places_observed(y) for _, _, y in rate_observations), default=2)
        prec_candidates = sorted(
            {p for p in self._precisions if p >= min(observed_dp, 3)}
            | {max(default_precision, observed_dp)}
        )

        # Restrict precisions to exact Decimal scale fits
        surviving: list[ArithmeticHypothesis] = []
        all_nonneg = all(x >= 0 for x, _, _ in rate_observations)
        for prec in prec_candidates:
            if prec < observed_dp:
                continue
            for mode in self._modes:
                # Over non-negative domain, floor and truncate are mathematically identical
                if all_nonneg and mode == "truncate" and "floor" in self._modes:
                    continue
                ok = True
                for x, rate, y_obs in rate_observations:
                    raw = to_decimal(x) * to_decimal(rate)
                    pred = float(quantize_decimal(raw, mode=mode, precision=prec))
                    if abs(pred - float(y_obs)) > self._tol:
                        ok = False
                        break
                if ok:
                    surviving.append(ArithmeticHypothesis(rounding_mode=mode, precision=prec))

        if not surviving:
            # Fallback to tolerance-relaxed closest fit so inference stays informative
            best_mode = "round_half_even"
            best_prec = max(default_precision, observed_dp)
            best_err = float("inf")
            for mode in self._modes:
                err = sum(
                    abs(
                        float(
                            quantize_decimal(
                                to_decimal(x) * to_decimal(r), mode=mode, precision=best_prec
                            )
                        )
                        - float(y)
                    )
                    for x, r, y in rate_observations
                )
                if err < best_err:
                    best_err = err
                    best_mode = mode
            chosen = ArithmeticHypothesis(best_mode, best_prec)
            return ArithmeticInferenceResult(
                surviving_modes=[chosen],
                inferred_mode=best_mode,
                inferred_precision=best_prec,
                is_ambiguous=False,
                distinguishing_probes=[],
            )

        # Prefer default_precision (usually 2) to prevent trailing-zero collapse to 0/1dp
        surv_precs = sorted({h.precision for h in surviving})
        pref_prec = default_precision if default_precision in surv_precs else surv_precs[0]
        at_pref_prec = [h for h in surviving if h.precision == pref_prec]
        sample_rate = rate_observations[-1][1]
        base_x = max(float(x) for x, _, _ in rate_observations)
        probes = self.propose_distinguishing_inputs(
            surviving=surviving if len(surv_precs) > 1 else at_pref_prec,
            rate=sample_rate,
            base_x=base_x,
            precision=pref_prec,
        )
        # Prefer standard round_half_even tie-break if multiple remain indistinguishable
        preferred = next(
            (h for h in at_pref_prec if h.rounding_mode == "round_half_even"), at_pref_prec[0]
        )
        return ArithmeticInferenceResult(
            surviving_modes=at_pref_prec,
            inferred_mode=preferred.rounding_mode,
            inferred_precision=preferred.precision,
            is_ambiguous=bool(probes) and (len(at_pref_prec) > 1 or len(surv_precs) > 1),
            distinguishing_probes=probes,
        )

    def propose_distinguishing_inputs(
        self,
        *,
        surviving: list[ArithmeticHypothesis],
        rate: float,
        base_x: float,
        precision: int = 2,
    ) -> list[float]:
        """Generate Decimal inputs separating surviving rounding conventions and precisions."""
        if len(surviving) <= 1 or rate <= 0:
            return []

        rate_d = to_decimal(rate)
        step = Decimal("1") if precision == 0 else Decimal(f"1e-{precision}")
        half = step / Decimal("2")
        sub_step = step / Decimal("4")

        base_dec = to_decimal(round(base_x, 2))
        base_prod = (base_dec * rate_d).quantize(Decimal("1"), rounding=ROUND_CEILING)
        if base_prod <= 0:
            base_prod = Decimal("1")
        target_raws = [
            base_prod + Decimal("2") * step + half,  # even-digit tie (half_even vs half_up/ceil)
            base_prod + Decimal("3") * step + half,  # odd-digit tie (half_even/ceil vs floor)
            base_prod + Decimal("2") * step + sub_step,  # quarter below mid (round vs ceil)
            base_prod + Decimal("2") * step + Decimal("3") * sub_step,  # quarter above mid
        ]
        candidates: list[float] = []
        for raw_t in target_raws:
            q_exact = raw_t / rate_d
            # Try exact Decimal quotient without truncating below tie boundary
            for round_q in (ROUND_CEILING, ROUND_HALF_UP):
                cand_d = q_exact.quantize(Decimal("1e-4"), rounding=round_q)
                exact_cand = float(cand_d)
                if exact_cand >= base_x and exact_cand not in candidates:
                    candidates.append(exact_cand)

        # Scan 2dp cents over $2.50 span + 0.005 half-cent and 0.125 eighth-unit offsets
        for k in range(1, 250):
            cx = float(base_dec + (Decimal("0.01") * k))
            if cx not in candidates:
                candidates.append(cx)
        for k in range(1, 60):
            cx = float(base_dec + Decimal("0.005") + (Decimal("0.01") * k))
            if cx not in candidates:
                candidates.append(cx)
        base_int = Decimal(int(base_dec)) + Decimal("1")
        for m in range(1, 16):
            cx = float(base_int + (Decimal("0.125") * m))
            if cx >= base_x and cx not in candidates:
                candidates.append(cx)

        # Score each candidate by which unordered pairs of surviving hypotheses it splits
        pairs: list[tuple[int, int]] = [
            (i, j) for i in range(len(surviving)) for j in range(i + 1, len(surviving))
        ]
        cand_rows: list[tuple[int, int, float, frozenset[tuple[int, int]]]] = []
        for cx in candidates:
            raw_p = to_decimal(cx) * rate_d
            preds = [
                str(quantize_decimal(raw_p, mode=h.rounding_mode, precision=h.precision))
                for h in surviving
            ]
            if len(set(preds)) <= 1:
                continue
            split_pairs = frozenset((i, j) for i, j in pairs if preds[i] != preds[j])
            is_clean_2dp = 0 if abs(cx - round(cx, 2)) < 1e-9 else 1
            cand_rows.append((len(set(preds)), is_clean_2dp, cx, split_pairs))

        if not cand_rows:
            return []

        # Greedily select probes covering distinct surviving pairs (separating half_even vs half_up)
        chosen: list[float] = []
        uncovered: set[tuple[int, int]] = set(pairs)
        remaining = list(cand_rows)
        while remaining and len(chosen) < 8:
            remaining.sort(
                key=lambda row: (
                    -len(row[3] & uncovered),
                    -row[0],
                    row[1],
                    row[2],
                )
            )
            best = remaining.pop(0)
            chosen.append(best[2])
            newly_covered = best[3] & uncovered
            if newly_covered:
                uncovered -= newly_covered
            if not uncovered:
                # Reset uncovered so extra probes still diversify pairwise coverage
                uncovered = set(pairs)
        return chosen


def evaluate_piecewise_arithmetic(
    *,
    x: float,
    tiers: list[dict[str, Any]],
    rounding: str = "round_half_even",
    precision: int = 2,
    inclusive: bool = True,
) -> dict[str, Any]:
    """Evaluate a piecewise tiered expression with exact Decimal rounding."""
    ordered = sorted(tiers, key=lambda t: float(t["min_spend"]), reverse=True)
    x_d = to_decimal(x)
    rate_d = Decimal("0")
    for tier in ordered:
        t_min = to_decimal(tier["min_spend"])
        t_inc = bool(tier.get("inclusive", inclusive))
        matched = (x_d >= t_min) if t_inc else (x_d > t_min)
        if matched:
            rate_d = to_decimal(tier["rate"])
            break
    disc = apply_rounding(x_d * rate_d, mode=rounding, precision=precision)
    total = apply_rounding(
        max(Decimal("0"), x_d - to_decimal(disc)), mode="round_half_even", precision=precision
    )
    return {"discount": disc, "total": total, "eligible": rate_d > Decimal("0")}
