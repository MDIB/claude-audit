"""
ProjectSelectScreen — startup screen to pick which projects to monitor.
Shows only projects active within the configured threshold.
"""
from __future__ import annotations

import time
from pathlib import Path

from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Footer, Label, SelectionList
from textual.widgets.selection_list import Selection
from textual.containers import Vertical

from claude_audit.config import Config
from claude_audit.parser import parse_log_file


def _minutes_ago(path: Path) -> float:
    try:
        mtime = path.stat().st_mtime
        return (time.time() - mtime) / 60
    except OSError:
        return float("inf")


def _project_stats(log_path: Path) -> tuple[int, int]:
    """Return (total_entries, session_count) for a log file."""
    try:
        entries, _ = parse_log_file(str(log_path), char_limit=None)
        sessions = {e.session_id for e in entries}
        return len(entries), len(sessions)
    except OSError:
        return 0, 0


def _active_projects(config: Config, show_all: bool = False) -> list[tuple[str, Path, float, int, int]]:
    """
    Returns list of (project_name, log_path, minutes_ago, entry_count, session_count) sorted by recency.
    If show_all is True, returns ALL projects regardless of active threshold.
    Otherwise includes ALL projects when none are active (so the screen is never empty).
    """
    audit_path = config.audit_path
    if not audit_path.exists():
        return []

    all_logs = []
    for p in sorted(audit_path.glob("*.log"), key=lambda p: -p.stat().st_mtime if p.exists() else 0):
        mins = _minutes_ago(p)
        entry_count, session_count = _project_stats(p)
        all_logs.append((p.stem, p, mins, entry_count, session_count))

    if show_all:
        return all_logs

    active = [(name, path, mins, ec, sc) for name, path, mins, ec, sc in all_logs
              if mins <= config.active_threshold_minutes]
    return active if active else all_logs


class ProjectSelectScreen(Screen):
    """Multi-checkbox project picker. Navigates to MainScreen on confirm."""

    BINDINGS = [
        Binding("enter", "confirm", "Open", key_display="Enter", priority=True),
        Binding("a", "toggle_all", "Toggle All", key_display="a", priority=True),
        Binding("A", "show_all", "Active Only", key_display="A"),
        Binding("r", "refresh", "Refresh", key_display="r"),
        Binding("q", "quit", "Quit", key_display="q"),
        Binding("?", "help", "Help", key_display="?", priority=True),
    ]

    DEFAULT_CSS = """
    ProjectSelectScreen {
        layout: vertical;
    }
    ProjectSelectScreen > Vertical {
        align: center middle;
        height: 1fr;
    }
    ProjectSelectScreen Vertical > Vertical {
        width: 76;
        height: auto;
        max-height: 80%;
        background: $surface;
        border: round $primary;
        padding: 1 2;
    }
    ProjectSelectScreen Label#title {
        text-style: bold;
        color: $accent;
        margin-bottom: 1;
    }
    ProjectSelectScreen SelectionList {
        height: auto;
        max-height: 24;
    }
    ProjectSelectScreen Footer {
        background: $primary-darken-2;
    }
    """

    def __init__(self, config: Config, show_all: bool = True) -> None:
        super().__init__()
        self._config = config
        self._show_all = show_all

    def compose(self) -> ComposeResult:
        projects = _active_projects(self._config, show_all=self._show_all)
        mode = "ALL projects" if self._show_all else "active projects"
        with Vertical():
            with Vertical():
                yield Label(f"claude-audit  —  select projects ({mode})", id="title")
                if not projects:
                    yield Label(f"[red]No log files found in {self._config.audit_dir}[/red]")
                else:
                    selections = [
                        Selection(
                            self._format_project(name, mins, entry_count, session_count),
                            str(path),
                            initial_state=(mins <= self._config.active_threshold_minutes or self._show_all),
                        )
                        for name, path, mins, entry_count, session_count in projects
                    ]
                    yield SelectionList(*selections, id="project_list")
        yield Footer()

    def _format_project(self, name: str, mins: float, entry_count: int, session_count: int) -> str:
        time_str = f"{mins:.0f}m ago" if mins < float("inf") else "unknown"
        return f"{name}  [dim]({time_str} | {entry_count} cmds | {session_count} sess)[/dim]"

    def action_confirm(self) -> None:
        try:
            sel_list = self.query_one("#project_list", SelectionList)
        except Exception:
            return
        selected = list(sel_list.selected)
        if not selected:
            return
        from claude_audit.screens.main_screen import MainScreen
        self.app.push_screen(MainScreen(selected, self._config))

    def action_toggle_all(self) -> None:
        try:
            sel_list = self.query_one("#project_list", SelectionList)
        except Exception:
            return
        if len(sel_list.selected) == sel_list.option_count:
            sel_list.deselect_all()
        else:
            sel_list.select_all()

    def action_show_all(self) -> None:
        """Toggle between showing ALL projects and only active projects."""
        self.app.pop_screen()
        self.app.push_screen(ProjectSelectScreen(self._config, show_all=not self._show_all))

    def action_refresh(self) -> None:
        self.app.pop_screen()
        self.app.push_screen(ProjectSelectScreen(self._config, show_all=self._show_all))

    def action_quit(self) -> None:
        self.app.exit()

    def action_help(self) -> None:
        from claude_audit.widgets.help_overlay import HelpOverlay
        self.app.push_screen(HelpOverlay(context="project_select"))
