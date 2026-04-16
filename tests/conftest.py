"""Shared pytest fixtures for ai-exporter tests."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

ARTIFACTS_DIR = Path(__file__).parent / "_artifacts"


@pytest.fixture(scope="session", autouse=True)
def _prepare_artifacts_dir():
    """Wipe and recreate the artifacts directory once per session."""
    if ARTIFACTS_DIR.exists():
        shutil.rmtree(ARTIFACTS_DIR)
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    yield ARTIFACTS_DIR


@pytest.fixture
def artifacts_dir() -> Path:
    """Stable, predictable directory where tests write human-verifiable outputs."""
    return ARTIFACTS_DIR


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Print a banner pointing at the artifacts directory after the run."""
    if ARTIFACTS_DIR.exists() and any(ARTIFACTS_DIR.iterdir()):
        tr = terminalreporter
        tr.write_sep("=", "verifiable test artifacts", bold=True)
        tr.write_line(f"Artifacts written to: {ARTIFACTS_DIR}")
        tr.write_line("Open the .svg files in a browser and inspect the .json / .pgf")
        tr.write_line("files in any text editor to verify authenticity.")
