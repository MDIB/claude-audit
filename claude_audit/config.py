"""Load claude-audit configuration from config.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_SEARCH_PATHS = [
    Path(__file__).parent.parent / "config.yaml",           # repo root (dev)
    Path.home() / ".config" / "claude-audit" / "config.yaml",  # XDG fallback
]


@dataclass
class Config:
    audit_dir: str = field(default_factory=lambda: str(Path.home() / ".claude" / "audit"))
    active_threshold_minutes: int = 10
    default_history_chars: int = 50000  # ~150-200 entries by default
    history_load_step_chars: int = 50000

    @property
    def audit_path(self) -> Path:
        return Path(self.audit_dir).expanduser()


def load_config() -> Config:
    for path in _SEARCH_PATHS:
        if path.exists():
            with open(path) as f:
                data = yaml.safe_load(f) or {}
            return Config(
                audit_dir=data.get("audit_dir", str(Path.home() / ".claude" / "audit")),
                active_threshold_minutes=int(data.get("active_threshold_minutes", 10)),
                default_history_chars=int(data.get("default_history_chars", 2000)),
                history_load_step_chars=int(data.get("history_load_step_chars", 2000)),
            )
    return Config()
