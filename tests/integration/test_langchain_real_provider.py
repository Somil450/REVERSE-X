"""Stage B integration test: real LangChainChatProvider over HTTP + LangGraph workflow."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from adapters.llm.providers import LangChainChatProvider, build_llm_provider
from core.config import Settings
from core.domain.models import JobStatus, ScopePolicy
from core.exceptions import ValidationError
from core.hypotheses.generator import HypothesisGenerator
from core.orchestration.graph import ReverseXGraphState, ReverseXWorkflowRunner


@pytest.fixture()
def openai_compat_llm_server() -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """Run an HTTP OpenAI-compatible `/v1/chat/completions` endpoint returning JSON hypotheses."""
    recorded_requests: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            recorded_requests.append(body)

            user_msg = ""
            for m in body.get("messages", []):
                if m.get("role") == "user":
                    user_msg = str(m.get("content", ""))

            # Inspect observations passed in prompt to verify non-canned hypothesis generation
            if "fail_json" in user_msg:
                content = "not valid json"
            else:
                content = json.dumps(
                    {
                        "hypotheses": [
                            {
                                "name": "LLM Proposed 12.5% Discount",
                                "description": "Linear 12.5% pricing rule inferred from traces",
                                "rule_kind": "percentage_discount",
                                "params": {"rate": 0.125},
                                "expression": "",
                            },
                            {
                                "name": "LLM Proposed Expression Rule",
                                "description": "Threshold >= 80 gives 10 off",
                                "rule_kind": "expression",
                                "params": {},
                                "expression": (
                                    "{'discount': 10.0, 'total': subtotal - 10.0} "
                                    "if subtotal >= 80 else "
                                    "{'discount': 0.0, 'total': subtotal}"
                                ),
                            },
                        ]
                    }
                )

            payload = {
                "id": "chatcmpl-test-1",
                "object": "chat.completion",
                "model": body.get("model", "local-test-model"),
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 142, "completion_tokens": 68, "total_tokens": 210},
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode("utf-8"))

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/v1", recorded_requests
    finally:
        server.shutdown()
        server.server_close()


def test_build_llm_provider_rejects_missing_credentials() -> None:
    cfg_openai = Settings(
        _env_file=None, llm_provider="openai", openai_api_key="", openai_base_url=""
    )
    with pytest.raises(ValidationError):
        build_llm_provider(cfg_openai)

    cfg_anthropic = Settings(_env_file=None, llm_provider="anthropic", anthropic_api_key="")
    with pytest.raises(ValidationError):
        build_llm_provider(cfg_anthropic)


async def test_real_langchain_http_provider_and_langgraph_workflow(
    openai_compat_llm_server: tuple[str, list[dict[str, Any]]],
    tmp_path: Path,
) -> None:
    base_url, recorded = openai_compat_llm_server
    cfg = Settings(
        _env_file=None,
        llm_provider="openai",
        llm_model="qwen2.5-coder:14b",
        openai_base_url=base_url,
        openai_api_key="test-not-logged",
    )
    provider = build_llm_provider(cfg)
    assert isinstance(provider, LangChainChatProvider)

    # 1. Verify unseen observation hypothesis generation & real token tracking
    gen = HypothesisGenerator(provider)
    unseen_obs = [
        {
            "inputs": {"subtotal": 40},
            "output": {"discount": 0.0, "total": 40.0},
            "status_code": 200,
        },
        {
            "inputs": {"subtotal": 80},
            "output": {"discount": 10.0, "total": 70.0},
            "status_code": 200,
        },
    ]
    hyps = await gen.generate_for_domain(
        rule_target="POST /api/quote",
        domain_hint="unseen pricing quote",
        observations=unseen_obs,
    )
    assert len(recorded) == 1
    assert "<untrusted_observation>" in recorded[0]["messages"][1]["content"]
    assert gen.last_tokens_used == 210
    assert provider.total_tokens_used == 210
    assert any(h.source == "llm_semantic" for h in hyps)

    # 2. Verify malformed LLM response failure is recorded cleanly without leaking credentials
    bad_hyps = await gen.generate_for_domain(
        rule_target="POST /api/quote",
        domain_hint="fail_json",
        observations=unseen_obs,
    )
    assert gen.last_llm_error is not None
    assert "test-not-logged" not in gen.last_llm_error
    assert len(bad_hyps) >= 1  # data-driven induced hypotheses still survive
    assert provider.call_history[-1]["status"] == "error"

    # 3. Execute full LangGraph workflow wired with real LangChainChatProvider
    runner = ReverseXWorkflowRunner(
        llm_provider=provider,
        generated_root=tmp_path / "gen",
        artifacts_root=tmp_path / "art",
    )
    final_state = await runner.run(
        ReverseXGraphState(
            job_id="job_lc_1",
            project_id="proj_lc_1",
            target_url="http://127.0.0.1:9999/",
            scope_policy=ScopePolicy(
                allowed_domains=["127.0.0.1"], allow_local_benchmark=True
            ).model_dump(mode="json"),
            step_index=0,
            execution_trace=[],
        ),
        thread_id="thread_lc_1",
    )
    assert final_state["job_status"] == JobStatus.COMPLETED.value
    assert final_state["llm_tokens_used"] >= 210
    assert "code_synthesis" in final_state["execution_trace"]
    assert "artifact_export" in final_state["execution_trace"]


async def test_ollama_wire_protocol_tokens_and_fail_closed_behavior() -> None:
    class _OllamaHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            body_raw = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8")
            if "error_500" in body_raw:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b"backend failure")
                return
            out = json.dumps(
                {
                    "model": "qwen2.5:7b",
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(
                            {
                                "hypotheses": [
                                    {
                                        "name": "Ollama 14% Tier",
                                        "description": "Inferred threshold",
                                        "rule_kind": "threshold_discount",
                                        "params": {"min_spend": 75.0, "rate": 0.14},
                                        "expression": "",
                                    }
                                ]
                            }
                        ),
                    },
                    "prompt_eval_count": 48,
                    "eval_count": 29,
                    "done": True,
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _OllamaHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        provider = build_llm_provider(
            Settings(
                _env_file=None,
                llm_provider="ollama",
                llm_model="qwen2.5:7b",
                ollama_base_url=f"http://127.0.0.1:{port}",
            )
        )
        gen = HypothesisGenerator(provider)
        hyps = await gen.generate_for_domain(
            rule_target="POST /api/quote",
            domain_hint="pricing quote",
            observations=[
                {"inputs": {"subtotal": 30}, "output": {"discount": 0.0}, "status_code": 200},
                {"inputs": {"subtotal": 100}, "output": {"discount": 14.0}, "status_code": 200},
            ],
        )
        assert gen.last_tokens_used == 77
        assert provider.total_tokens_used == 77
        assert any(h.source == "llm_semantic" for h in hyps)

        # HTTP 500 must raise cleanly instead of falling back to MockLLMProvider
        import httpx

        with pytest.raises(httpx.HTTPStatusError):
            await provider.generate_text(system_prompt="test", user_prompt="error_500")
    finally:
        srv.shutdown()
        srv.server_close()
