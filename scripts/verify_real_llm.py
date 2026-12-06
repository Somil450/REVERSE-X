"""Stage 3 verifier clearly separating mock, simulated HTTP, local Ollama, and external LLMs."""

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from adapters.llm.providers import (
    HttpOllamaChatModel,
    HttpOpenAICompatChatModel,
    LangChainChatProvider,
    build_llm_provider,
)
from core.config import Settings


class _HypothesisProbeSchema(BaseModel):
    rule_kind: str
    rate: float


async def _run_simulated_ollama_and_openai() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []

    class _DualLLMHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            if self.path.endswith("/api/chat"):
                body = json.dumps(
                    {
                        "model": "qwen2.5:7b-test",
                        "message": {
                            "role": "assistant",
                            "content": '{"rule_kind": "threshold_discount", "rate": 0.14}',
                        },
                        "prompt_eval_count": 41,
                        "eval_count": 19,
                        "done": True,
                    }
                ).encode("utf-8")
            elif "trigger_http_500" in raw:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b'{"error": "upstream unavailable"}')
                return
            else:
                body = json.dumps(
                    {
                        "id": "sim-oai-1",
                        "object": "chat.completion",
                        "model": "sim-gpt",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": '{"rule_kind": "percentage_discount", "rate": 0.12}',
                                },
                            }
                        ],
                        "usage": {"prompt_tokens": 37, "completion_tokens": 16, "total_tokens": 53},
                    }
                ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = HTTPServer(("127.0.0.1", 0), _DualLLMHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 1) Simulated OpenAI HTTP wire endpoint
        oai = LangChainChatProvider(
            provider_name="openai",
            model_name="sim-gpt",
            chat_model=HttpOpenAICompatChatModel(
                model_name="sim-gpt", base_url=f"http://127.0.0.1:{port}/v1", api_key="sim-key"
            ),
        )
        out_oai, usage_oai = await oai.generate_structured(
            system_prompt="Return structured hypothesis JSON.",
            user_prompt="Observed subtotal 100 -> discount 12",
            schema=_HypothesisProbeSchema,
        )
        results.append(
            {
                "tier": "simulated_http_openai_compat",
                "status": "PASSED",
                "output": out_oai.model_dump(),
                "tokens": usage_oai.total_tokens,
                "latency_ms": usage_oai.latency_ms,
            }
        )

        # 2) Simulated Ollama /api/chat wire endpoint
        oll = LangChainChatProvider(
            provider_name="ollama",
            model_name="qwen2.5:7b-test",
            chat_model=HttpOllamaChatModel(
                model_name="qwen2.5:7b-test", base_url=f"http://127.0.0.1:{port}"
            ),
        )
        out_oll, usage_oll = await oll.generate_structured(
            system_prompt="Return structured hypothesis JSON.",
            user_prompt="Observed subtotal 100 -> discount 14",
            schema=_HypothesisProbeSchema,
        )
        results.append(
            {
                "tier": "simulated_http_ollama_wire",
                "status": "PASSED",
                "output": out_oll.model_dump(),
                "tokens": usage_oll.total_tokens,
                "latency_ms": usage_oll.latency_ms,
            }
        )

        # 3) Verify HTTP 500 raises explicitly (no silent mock fallback)
        failed_cleanly = False
        try:
            await oai.generate_structured(
                system_prompt="Return structured hypothesis JSON.",
                user_prompt="trigger_http_500",
                schema=_HypothesisProbeSchema,
            )
        except Exception as exc:
            failed_cleanly = True
            results.append(
                {
                    "tier": "no_silent_mock_fallback_on_error",
                    "status": "PASSED",
                    "error_raised": f"{type(exc).__name__}",
                }
            )
        assert failed_cleanly
    finally:
        srv.shutdown()
        srv.server_close()
    return results


async def verify_real_llm_tiers(output_path: Path) -> dict[str, Any]:
    """Probe all 4 execution tiers and save factual telemetry."""
    settings = Settings()
    tiers: list[dict[str, Any]] = []

    # Tier 1: Mock provider explicit mode
    mock_prov = build_llm_provider(Settings(_env_file=None, llm_provider="mock"))
    t0 = time.perf_counter()
    m_res = await mock_prov.generate_text(system_prompt="Echo", user_prompt="Test mock tier")
    tiers.append(
        {
            "tier": "mock_provider_test",
            "status": "PASSED",
            "tokens": m_res.usage.total_tokens,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
    )

    # Tier 2: Simulated HTTP wire servers
    tiers.extend(await _run_simulated_ollama_and_openai())

    # Tier 3: Actual local Ollama daemon
    oll_cfg = Settings(
        _env_file=None, llm_provider="ollama", ollama_base_url=settings.ollama_base_url
    )
    try:
        real_oll = build_llm_provider(oll_cfg)
        resp = await real_oll.generate_structured(
            system_prompt="Return structured hypothesis JSON.",
            user_prompt="Observed subtotal 100 -> discount 10",
            schema=_HypothesisProbeSchema,
        )
        tiers.append(
            {
                "tier": "actual_local_ollama",
                "status": "PASSED",
                "model": settings.llm_model,
                "tokens": resp[1].total_tokens,
                "latency_ms": resp[1].latency_ms,
                "output": resp[0].model_dump(),
            }
        )
    except Exception as exc:
        tiers.append(
            {
                "tier": "actual_local_ollama",
                "status": "BLOCKED_HOST_UNAVAILABLE",
                "endpoint": settings.ollama_base_url,
                "error": f"{type(exc).__name__}: {str(exc)[:180]}",
            }
        )

    # Tier 4: Actual external LLM provider (OpenAI / Anthropic / Google)
    ext_detected = False
    for prov_name, has_key in (
        ("openai", bool(settings.openai_api_key)),
        ("anthropic", bool(settings.anthropic_api_key)),
        ("google", bool(settings.google_api_key)),
    ):
        if has_key:
            ext_detected = True
            try:
                ext_prov = build_llm_provider(Settings(_env_file=None, llm_provider=prov_name))
                ext_res = await ext_prov.generate_structured(
                    system_prompt="Return structured hypothesis JSON.",
                    user_prompt="Observed subtotal 100 -> discount 15",
                    schema=_HypothesisProbeSchema,
                )
                tiers.append(
                    {
                        "tier": f"actual_external_{prov_name}",
                        "status": "PASSED",
                        "tokens": ext_res[1].total_tokens,
                        "latency_ms": ext_res[1].latency_ms,
                        "output": ext_res[0].model_dump(),
                    }
                )
            except Exception as exc:
                tiers.append(
                    {
                        "tier": f"actual_external_{prov_name}",
                        "status": "FAILED",
                        "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                    }
                )
    if not ext_detected:
        tiers.append(
            {
                "tier": "actual_external_provider",
                "status": "BLOCKED_NO_API_KEY",
                "error": "OPENAI_API_KEY, ANTHROPIC_API_KEY, and GOOGLE_API_KEY are unset.",
            }
        )

    payload = {"tiers": tiers}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    for item in tiers:
        print(f"  [{item['status']:24s}] {item['tier']}")
    return payload


if __name__ == "__main__":
    asyncio.run(verify_real_llm_tiers(Path("benchmarks/results/real_llm_verification.json")))
