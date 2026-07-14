"""Pytest wrapper for the credential-guard shell fixture suite."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent


@pytest.mark.skipif(
    not (shutil.which("jq") and shutil.which("openssl") and shutil.which("bash")),
    reason="guard tests need bash, jq and openssl",
)
def test_guard_fixtures():
    result = subprocess.run(
        ["bash", str(REPO_ROOT / "tests" / "test_guard.sh")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, f"guard fixtures failed:\n{result.stdout}\n{result.stderr}"
