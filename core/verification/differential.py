"""Differential testing engine comparing controlled original and reconstructed apps."""

from typing import Any

import httpx

from core.behavior.normalizer import normalize_dynamic_values
from core.domain.behavior import BehavioralIR
from core.domain.verification import (
    CounterexampleRecord,
    DifferentialTrace,
    VerificationReport,
)
from core.security.policy import SecurityPolicyEngine
from core.verification.sandbox import safe_http_request


def _strip_dynamic(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if isinstance(v, str) and (v.startswith("<DYNAMIC:") or v in {"<UUID>", "<TIMESTAMP>"}):
                continue
            out[k] = _strip_dynamic(v)
        return out
    if isinstance(obj, list):
        return [_strip_dynamic(item) for item in obj]
    return obj


def _match_bodies(orig: Any, recon: Any) -> bool:
    norm_orig = _strip_dynamic(normalize_dynamic_values(orig))
    norm_recon = _strip_dynamic(normalize_dynamic_values(recon))
    if norm_orig == norm_recon:
        return True
    # Allow extra DB metadata (`id`, `created_at`) in reconstructed response if core keys match
    if isinstance(norm_orig, dict) and isinstance(norm_recon, dict) and norm_orig:
        return all(k in norm_recon and norm_recon[k] == v for k, v in norm_orig.items())
    return False


class DifferentialVerifier:
    """Executes equivalent trace suites against original and reconstructed URLs."""

    def __init__(self, *, timeout_sec: float = 5.0) -> None:
        self._timeout = timeout_sec

    async def verify(
        self,
        *,
        original_url: str,
        reconstructed_url: str,
        traces: list[DifferentialTrace],
        behavioral_ir: BehavioralIR | None = None,
        policy_engine: SecurityPolicyEngine | None = None,
    ) -> VerificationReport:
        """Execute all traces against both targets and record structured counterexamples."""
        total_steps = 0
        passed_steps = 0
        counterexamples: list[CounterexampleRecord] = []

        rule_by_ep: dict[str, str] = {}
        if behavioral_ir is not None:
            for r in behavioral_ir.rules:
                if r.target_endpoint:
                    rule_by_ep[r.target_endpoint] = r.rule_id

        async with (
            httpx.AsyncClient(
                base_url=original_url, timeout=self._timeout, follow_redirects=False
            ) as orig_client,
            httpx.AsyncClient(
                base_url=reconstructed_url, timeout=self._timeout, follow_redirects=False
            ) as recon_client,
        ):
            for trace in traces:
                for idx, step in enumerate(trace.steps):
                    total_steps += 1
                    method = step.method.upper()
                    body_arg = step.payload if method != "GET" else None

                    if policy_engine is not None:
                        orig_resp = await safe_http_request(
                            policy=policy_engine,
                            method=method,
                            url=f"{original_url.rstrip('/')}{step.path}",
                            json_body=body_arg,
                            headers=step.headers,
                            timeout_sec=self._timeout,
                        )
                    else:
                        orig_resp = await orig_client.request(
                            method, step.path, headers=step.headers, json=body_arg
                        )
                    recon_resp = await recon_client.request(
                        method, step.path, headers=step.headers, json=body_arg
                    )

                    try:
                        orig_body: Any = orig_resp.json()
                    except ValueError:
                        orig_body = orig_resp.text
                    try:
                        recon_body: Any = recon_resp.json()
                    except ValueError:
                        recon_body = recon_resp.text

                    status_ok = orig_resp.status_code == recon_resp.status_code
                    body_ok = _match_bodies(orig_body, recon_body)

                    if status_ok and body_ok:
                        passed_steps += 1
                    else:
                        reason = (
                            f"status_mismatch ({orig_resp.status_code} != {recon_resp.status_code})"
                            if not status_ok
                            else "normalized_body_mismatch"
                        )
                        counterexamples.append(
                            CounterexampleRecord(
                                trace_id=trace.trace_id,
                                step_index=idx,
                                method=method,
                                path=step.path,
                                input_payload=step.payload,
                                original_status=orig_resp.status_code,
                                reconstructed_status=recon_resp.status_code,
                                original_body=orig_body,
                                reconstructed_body=recon_body,
                                mismatch_reason=reason,
                                affected_rule_id=rule_by_ep.get(f"{method} {step.path}"),
                            )
                        )

        match_rate = round(passed_steps / total_steps, 4) if total_steps > 0 else 1.0
        return VerificationReport(
            total_steps=total_steps,
            passed_steps=passed_steps,
            match_rate=match_rate,
            counterexamples=counterexamples,
        )
