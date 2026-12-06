"""Provider-independent LLM abstraction protocol and usage telemetry."""

from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMUsage(BaseModel):
    """Token and cost telemetry for a single LLM invocation."""

    provider: str
    model: str
    prompt_version: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0


class LLMResponse(BaseModel):
    """Wrapper pairing structured or text output with usage metadata."""

    content: str
    usage: LLMUsage


class LLMProvider(Protocol):
    """Abstract provider interface implemented by Ollama, OpenAI, or Mock adapters."""

    @property
    def provider_name(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        prompt_version: str = "v1",
    ) -> tuple[T, LLMUsage]: ...

    async def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        prompt_version: str = "v1",
    ) -> LLMResponse: ...
