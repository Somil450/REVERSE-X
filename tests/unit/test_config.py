"""Unit tests for configuration and domain validation."""

import pytest
from pydantic import ValidationError

from core.config import Settings
from core.domain.models import ProjectCreate, ScopePolicy


def test_settings_defaults() -> None:
    cfg = Settings(_env_file=None)
    assert cfg.app_name == "REVERSE-X"
    assert cfg.default_max_actions >= 1
    assert cfg.llm_provider == "ollama"


def test_settings_rejects_invalid_database_url() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="not-a-db-url")


def test_project_create_validates_http_url() -> None:
    proj = ProjectCreate(name="Demo", target_url="http://127.0.0.1:9000/app")
    assert proj.target_url == "http://127.0.0.1:9000/app"

    with pytest.raises(ValidationError):
        ProjectCreate(name="Bad", target_url="ftp://example.com/file")


def test_scope_policy_normalizes_methods() -> None:
    policy = ScopePolicy(allowed_methods=["get", " post ", ""])
    assert policy.allowed_methods == ["GET", "POST"]
