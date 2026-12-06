# ADR-001: Modular Monolith & Clean Architecture

- **Status:** Accepted
- **Date:** 2026-12-06

## Context
REVERSE-X spans browser automation, network correlation, active automata learning, Z3 constraint solving, LangGraph orchestration, multi-target code generation, and differential testing. Deploying separate microservices prematurely would introduce serialization overhead, distributed debugging friction, and fragile local setups before the core reconstruction algorithms are validated.

## Decision
Implement REVERSE-X as a **Clean Modular Monolith** in Python 3.12+ with strict layer boundaries:
- `core/domain`: pure Pydantic v2 schemas.
- `core/interfaces`: abstract `Protocol` ports for repositories, LLM providers, browser drivers, and sandbox runners.
- `core/*`: domain logic depending only on `core/domain` and `core/interfaces`.
- `adapters/*`: concrete SQLAlchemy, Playwright, LangChain/Ollama, and filesystem implementations.
- `apps/api` and `workers/`: composition roots wiring adapters into core services.

## Consequences
- **Positive:** Fast local development, deterministic in-memory unit testing, transactional consistency in SQLite/PostgreSQL, and straightforward extraction of `workers/` into queue-backed processes once profiling justifies it.
- **Negative:** Discipline is required to prevent `core/*` from importing `adapters/*` or `apps/*` directly (enforced by tests/linting).
