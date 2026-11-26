"""Test support for code that goes through moac; a package's conftest imports the fixture."""

import os
from pathlib import Path

import pytest

from . import _account, _ledger, _profiles, _serve


@pytest.fixture(autouse=True)
def no_host_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No moac.toml, no inherited account, a ledger, account limits and serving locks of its own, whatever the machine or session running the tests."""
    monkeypatch.setattr(_profiles, "PATH", tmp_path / "moac.toml")
    monkeypatch.setattr(_account, "LIMITS", tmp_path / "limits.json")
    monkeypatch.setattr(_ledger, "PATH", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(_serve, "RUNTIME", tmp_path / "run")
    monkeypatch.delenv(_account.ENV_VAR, raising=False)
    monkeypatch.delenv(_account.CONFIG_DIR_VAR, raising=False)


def fake_claude(tmp_path: Path, monkeypatch, script: str) -> Path:
    """A `claude` on PATH that runs `script` (sh) instead; its argv arrives as "$@"."""
    fake = tmp_path / "claude"
    fake.write_text(f"#!/bin/sh\n{script}\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    return fake
