"""Unit tests for config loading."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from claude_audit.config import Config, load_config


def test_config_defaults():
    c = Config()
    assert c.active_threshold_minutes == 10
    assert c.default_history_chars == 50000
    assert c.history_load_step_chars == 50000
    assert ".claude/audit" in c.audit_dir


def test_config_audit_path():
    c = Config(audit_dir="/tmp/myaudit")
    assert c.audit_path == Path("/tmp/myaudit")


def test_load_config_from_file(tmp_path):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        "audit_dir: /tmp/test-audit\n"
        "active_threshold_minutes: 5\n"
        "default_history_chars: 1000\n"
        "history_load_step_chars: 500\n"
    )
    # Patch search paths
    import claude_audit.config as cfg_module
    original = cfg_module._SEARCH_PATHS[:]
    cfg_module._SEARCH_PATHS = [cfg_file]
    try:
        c = load_config()
        assert c.audit_dir == "/tmp/test-audit"
        assert c.active_threshold_minutes == 5
        assert c.default_history_chars == 1000
        assert c.history_load_step_chars == 500
    finally:
        cfg_module._SEARCH_PATHS = original


def test_load_config_no_file_uses_defaults(tmp_path):
    import claude_audit.config as cfg_module
    original = cfg_module._SEARCH_PATHS[:]
    cfg_module._SEARCH_PATHS = [tmp_path / "nonexistent.yaml"]
    try:
        c = load_config()
        assert c.active_threshold_minutes == 10
    finally:
        cfg_module._SEARCH_PATHS = original
