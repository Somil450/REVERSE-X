# ADR-002: Provider-Independent LLM Abstraction & SCARE Grounding

- **Status:** Accepted
- **Date:** 2026-12-06

## Context
Recent research on Agentic Automata Learning shows that pure LLMs fail at long-horizon state tracking and issue uninformative queries, while hardcoded single-vendor LLM integrations create operational lock-in and fail offline/local deployments.

## Decision
1. Abstract all model calls behind `core/interfaces/llm.py` (`LLMProvider` protocol) implemented in `adapters/llm/` via LangChain, supporting local Ollama models, external OpenAI/Anthropic/Gemini-compatible providers, and deterministic test doubles for CI.
2. Restrict LLMs to semantic interpretation, structured candidate hypothesis generation, and complex rule synthesis—never state bookkeeping, experiment scoring, or equivalence claims.
3. Compute Information Gain (`IG(e)`) strictly from executable candidate model predictions rather than LLM self-reported confidence numbers.

## Consequences
- **Positive:** Reproducible experiments without vendor lock-in, lower token usage, and mathematically grounded experiment selection.
- **Negative:** Requires maintaining structured candidate hypothesis evaluators alongside LLM prompt templates.
