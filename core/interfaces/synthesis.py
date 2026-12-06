"""Pluggable interfaces for multi-target backend, database, and frontend synthesis."""

from pathlib import Path
from typing import Protocol

from core.domain.behavior import BehavioralIR
from core.domain.discovery import DiscoveryResult
from core.domain.network import NetworkIntelligenceReport


class BackendGenerator(Protocol):
    """Port for pluggable backend code generators (FastAPI, future Node.js, Spring Boot)."""

    @property
    def target_framework(self) -> str: ...

    def generate(
        self,
        *,
        output_dir: Path,
        ir: BehavioralIR,
        network_report: NetworkIntelligenceReport,
    ) -> dict[str, object]: ...


class PersistenceGenerator(Protocol):
    """Port for database schema, ORM, migration, seed, and ER diagram synthesis."""

    def generate(
        self,
        *,
        output_dir: Path,
        ir: BehavioralIR,
    ) -> dict[str, object]: ...


class FrontendGenerator(Protocol):
    """Port for independent frontend application synthesis (React/TS, etc.)."""

    @property
    def target_framework(self) -> str: ...

    def generate(
        self,
        *,
        output_dir: Path,
        ir: BehavioralIR,
        discovery: DiscoveryResult,
        network_report: NetworkIntelligenceReport,
    ) -> dict[str, object]: ...
