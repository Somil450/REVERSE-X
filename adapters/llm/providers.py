"""Provider-independent LangChain LLM adapters with token/cost accounting and prompt versioning."""

import time
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel

from core.config import Settings
from core.interfaces.llm import LLMProvider, LLMResponse, LLMUsage

T = TypeVar("T", bound=BaseModel)


class MockLLMProvider:
    """Deterministic test/offline LLM provider using registered structured handlers."""

    def __init__(
        self,
        *,
        model_name: str = "mock-deterministic-v1",
        structured_handler: Callable[[type[BaseModel], str], BaseModel] | None = None,
    ) -> None:
        self._model = model_name
        self._handler = structured_handler
        self.total_tokens_used = 0
        self.call_history: list[dict[str, str]] = []

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_name(self) -> str:
        return self._model

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        prompt_version: str = "v1",
    ) -> tuple[T, LLMUsage]:
        t0 = time.perf_counter()
        self.call_history.append({"prompt_version": prompt_version, "schema": schema.__name__})
        if self._handler is not None:
            result = self._handler(schema, user_prompt)
            assert isinstance(result, schema)
        else:
            result = schema()

        in_tok = max(1, len(system_prompt + user_prompt) // 4)
        out_tok = max(1, len(result.model_dump_json()) // 4)
        self.total_tokens_used += in_tok + out_tok
        usage = LLMUsage(
            provider=self.provider_name,
            model=self._model,
            prompt_version=prompt_version,
            input_tokens=in_tok,
            output_tokens=out_tok,
            total_tokens=in_tok + out_tok,
            estimated_cost_usd=0.0,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
        return result, usage

    async def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        prompt_version: str = "v1",
    ) -> LLMResponse:
        t0 = time.perf_counter()
        self.call_history.append({"prompt_version": prompt_version, "schema": "text"})
        content = "Mock LLM deterministic response"
        in_tok = max(1, len(system_prompt + user_prompt) // 4)
        out_tok = len(content) // 4
        self.total_tokens_used += in_tok + out_tok
        return LLMResponse(
            content=content,
            usage=LLMUsage(
                provider=self.provider_name,
                model=self._model,
                prompt_version=prompt_version,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            ),
        )


class LangChainChatProvider:
    """LangChain-backed provider supporting Ollama and OpenAI-compatible endpoints."""

    def __init__(self, *, provider_name: str, model_name: str, chat_model: Any) -> None:
        self._provider = provider_name
        self._model_name = model_name
        self._chat = chat_model
        self.total_tokens_used = 0

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def model_name(self) -> str:
        return self._model_name

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        prompt_version: str = "v1",
    ) -> tuple[T, LLMUsage]:
        from langchain_core.messages import HumanMessage, SystemMessage

        t0 = time.perf_counter()
        structured = self._chat.with_structured_output(schema)
        result = await structured.ainvoke(
            [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
        )
        assert isinstance(result, schema)
        in_tok = max(1, len(system_prompt + user_prompt) // 4)
        out_tok = max(1, len(result.model_dump_json()) // 4)
        self.total_tokens_used += in_tok + out_tok
        return result, LLMUsage(
            provider=self._provider,
            model=self._model_name,
            prompt_version=prompt_version,
            input_tokens=in_tok,
            output_tokens=out_tok,
            total_tokens=in_tok + out_tok,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )

    async def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        prompt_version: str = "v1",
    ) -> LLMResponse:
        from langchain_core.messages import HumanMessage, SystemMessage

        t0 = time.perf_counter()
        msg = await self._chat.ainvoke(
            [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
        )
        text = str(getattr(msg, "content", msg))
        in_tok = max(1, len(system_prompt + user_prompt) // 4)
        out_tok = max(1, len(text) // 4)
        self.total_tokens_used += in_tok + out_tok
        return LLMResponse(
            content=text,
            usage=LLMUsage(
                provider=self._provider,
                model=self._model_name,
                prompt_version=prompt_version,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            ),
        )


def build_llm_provider(settings: Settings) -> LLMProvider:
    """Factory creating the configured provider-independent LLM client."""
    if settings.llm_provider == "mock":
        return MockLLMProvider(model_name=settings.llm_model)

    if settings.llm_provider == "ollama":
        try:
            from langchain_ollama import ChatOllama  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "langchain-ollama is not installed; install optional extra .[llm-providers]"
            ) from exc
        chat = ChatOllama(
            model=settings.llm_model, base_url=settings.ollama_base_url, temperature=0
        )
        return LangChainChatProvider(
            provider_name="ollama", model_name=settings.llm_model, chat_model=chat
        )

    if settings.llm_provider == "openai":
        try:
            from langchain_openai import ChatOpenAI  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "langchain-openai is not installed; install optional extra .[llm-providers]"
            ) from exc
        chat = ChatOpenAI(
            model=settings.llm_model,
            api_key=settings.openai_api_key,
            temperature=0,
        )
        return LangChainChatProvider(
            provider_name="openai", model_name=settings.llm_model, chat_model=chat
        )

    return MockLLMProvider(model_name=f"fallback-{settings.llm_model}")
