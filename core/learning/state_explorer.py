"""Generalized state-transition exploration, coverage tracking, and guard refinement."""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from core.domain.behavior import IRUnknown
from core.domain.scare import ExecutableRuleSpec

StateProbeFn = Callable[[dict[str, Any]], Awaitable[tuple[dict[str, Any], int]]]
StateResetFn = Callable[[], Awaitable[None]]

DEFAULT_STATE_VOCABULARY: tuple[str, ...] = (
    "DRAFT",
    "QUEUED",
    "TODO",
    "PENDING",
    "OPEN",
    "HOLD",
    "STAGED",
    "TRIAGED",
    "IN_PROGRESS",
    "REVIEW",
    "VERIFIED",
    "ESCALATED",
    "APPROVED",
    "READY",
    "ACTIVE",
    "DONE",
    "RESOLVED",
    "DEPLOYED",
    "DISPATCHED",
    "CLOSED",
    "CANCELLED",
)

_STATE_TOKEN_RE = re.compile(r"\b([A-Z][A-Z0-9_]{2,20})\b")


def extract_candidate_states_from_data(
    observations: list[dict[str, Any]],
    ui_texts: list[str] | None = None,
) -> list[str]:
    """Discover state identifiers from observed payloads, responses, errors, and UI text."""
    discovered: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        cleaned = tok.strip()
        if (
            cleaned
            and cleaned not in seen
            and cleaned not in {"HTTP", "POST", "GET", "JSON", "OK", "API", "SQL", "URL"}
        ):
            seen.add(cleaned)
            discovered.append(cleaned)

    for obs in observations:
        inp = obs.get("inputs", {})
        out = obs.get("output", {})
        if isinstance(inp, dict):
            for k in ("current_state", "state", "status", "from_state"):
                if k in inp and inp[k]:
                    _add(str(inp[k]))
        if isinstance(out, dict):
            for k in ("next_state", "current_state", "state", "status"):
                if k in out and out[k]:
                    _add(str(out[k]))
            detail = str(out.get("detail", ""))
            for m in _STATE_TOKEN_RE.findall(detail):
                _add(m)

    for txt in ui_texts or []:
        for m in _STATE_TOKEN_RE.findall(txt):
            _add(m)

    for std in DEFAULT_STATE_VOCABULARY:
        _add(std)
    return discovered


@dataclass
class StateTransitionCell:
    """Recorded transition outcome for one `(source_state, endpoint)` cell."""

    source_state: str
    endpoint: str
    status_code: int
    accepted: bool
    next_state: str | None = None
    response_body: dict[str, Any] = field(default_factory=dict)


@dataclass
class StateExplorationResult:
    """Complete state-machine exploration output with explicit coverage & unknown reporting."""

    endpoint: str
    allowed_from: list[str]
    rejected_from: list[str]
    next_state: str
    cells: list[StateTransitionCell]
    untested_states: list[str]
    coverage_ratio: float
    complete_coverage: bool
    rule_spec: ExecutableRuleSpec | None
    unknowns: list[IRUnknown] = field(default_factory=list)


class StateTransitionExplorer:
    """Tracks state-action coverage and actively schedules missing transition probes."""

    def __init__(self, *, vocabulary: tuple[str, ...] = DEFAULT_STATE_VOCABULARY) -> None:
        self._vocab = vocabulary

    async def explore_endpoint(
        self,
        *,
        endpoint: str,
        base_payload: dict[str, Any],
        initial_observations: list[dict[str, Any]],
        probe_fn: StateProbeFn,
        reset_fn: StateResetFn | None = None,
        ui_texts: list[str] | None = None,
        max_probes: int = 24,
        state_field: str = "current_state",
        state_space_known: bool = False,
    ) -> StateExplorationResult:
        """Discover all valid source states & transitions for an endpoint within `max_probes`."""
        candidates = extract_candidate_states_from_data(initial_observations, ui_texts=ui_texts)
        for v in self._vocab:
            if v not in candidates:
                candidates.append(v)

        cells_by_state: dict[str, StateTransitionCell] = {}
        for obs in initial_observations:
            inp = obs.get("inputs", {})
            out = obs.get("output", {})
            st_code = int(obs.get("status_code", 200))
            if isinstance(inp, dict) and state_field in inp:
                src = str(inp[state_field])
                nxt = (
                    str(out["next_state"])
                    if isinstance(out, dict) and out.get("next_state")
                    else None
                )
                cells_by_state[src] = StateTransitionCell(
                    source_state=src,
                    endpoint=endpoint,
                    status_code=st_code,
                    accepted=st_code < 400,
                    next_state=nxt,
                    response_body=out if isinstance(out, dict) else {},
                )

        # Systematically cover missing source states using reproducible reset when needed
        probes_used = 0
        for st_cand in candidates:
            if st_cand in cells_by_state:
                continue
            if probes_used >= max_probes:
                break
            if reset_fn is not None:
                await reset_fn()
            payload = {**base_payload, state_field: st_cand}
            out_r, code_r = await probe_fn(payload)
            probes_used += 1
            nxt_r = (
                str(out_r["next_state"])
                if isinstance(out_r, dict) and out_r.get("next_state")
                else None
            )
            cells_by_state[st_cand] = StateTransitionCell(
                source_state=st_cand,
                endpoint=endpoint,
                status_code=int(code_r),
                accepted=int(code_r) < 400,
                next_state=nxt_r,
                response_body=out_r if isinstance(out_r, dict) else {},
            )

        allowed = sorted(c.source_state for c in cells_by_state.values() if c.accepted)
        rejected = sorted(c.source_state for c in cells_by_state.values() if not c.accepted)
        next_states = [c.next_state for c in cells_by_state.values() if c.accepted and c.next_state]
        inferred_next = next_states[0] if next_states else "ACTIVE"

        untested = [c for c in candidates if c not in cells_by_state]
        coverage_ratio = len(cells_by_state) / max(1, len(candidates))
        complete_cov = state_space_known and len(untested) == 0

        rule_spec: ExecutableRuleSpec | None = None
        if allowed or rejected:
            rule_spec = ExecutableRuleSpec(
                rule_kind="state_guard",
                params={"allowed_from": allowed, "next_state": inferred_next},
            )

        unknowns: list[IRUnknown] = []
        if untested:
            unknowns.append(
                IRUnknown(
                    area=f"state_guard:{endpoint}",
                    description=(
                        f"State exploration covered {len(cells_by_state)}/{len(candidates)} "
                        f"candidate states on {endpoint}; {len(untested)} remain untested "
                        f"(budget limit={max_probes})."
                    ),
                    reason="budget_exhausted"
                    if probes_used >= max_probes
                    else "insufficient_observations",
                    candidate_hypotheses=[f"allow transition from {u}" for u in untested[:5]],
                )
            )
        elif not state_space_known:
            # Never falsely assert closed-world finality without known closed enum
            unknowns.append(
                IRUnknown(
                    area=f"state_guard:{endpoint}",
                    description=(
                        f"Tested {len(cells_by_state)} enumerated states for {endpoint} "
                        f"(allowed={allowed}); unseen states outside vocabulary remain unknown."
                    ),
                    reason="insufficient_observations",
                    candidate_hypotheses=[f"allowed_from == {allowed}"],
                )
            )

        return StateExplorationResult(
            endpoint=endpoint,
            allowed_from=allowed,
            rejected_from=rejected,
            next_state=inferred_next,
            cells=list(cells_by_state.values()),
            untested_states=untested,
            coverage_ratio=round(coverage_ratio, 4),
            complete_coverage=complete_cov,
            rule_spec=rule_spec,
            unknowns=unknowns,
        )
