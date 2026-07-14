"""
MainScreen — multi-panel view, one ProjectPanel per selected project.
Layout: 1 project = full width; 2 = side-by-side; 3+ = vertical stack.
"""
from __future__ import annotations

from pathlib import Path

from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer

from claude_audit.config import Config
from claude_audit.widgets.project_panel import ProjectPanel


class MainScreen(Screen):
    # Nothing auto-focuses on open: the search Input is hidden until "/" and
    # must not swallow the screen's key bindings (r/q/s/A/?).
    AUTO_FOCUS = ""  # empty selector = focus nothing (None would inherit the App default "*")

    BINDINGS = [
        Binding("r", "reselect", "Projects", key_display="r"),
        Binding("q", "quit", "Quit", key_display="q"),
        Binding("slash", "focus_search", "Search", key_display="/"),
        Binding("s", "focus_session", "Sessions", key_display="s"),
        Binding("A", "load_all", "Load All", key_display="A"),
        Binding("page_up", "page_up", "More", key_display="PgUp"),
        Binding("?", "help", "Help", key_display="?", priority=True),
    ]

    DEFAULT_CSS = """
    MainScreen Horizontal {
        height: 1fr;
    }
    MainScreen Vertical {
        height: 1fr;
    }
    MainScreen Footer {
        background: $primary-darken-2;
    }
    """

    def __init__(self, log_paths: list[str], config: Config) -> None:
        super().__init__()
        self._log_paths = log_paths
        self._config = config

    def compose(self) -> ComposeResult:
        panels = [
            ProjectPanel(
                project_name=Path(p).stem,
                log_path=p,
                config=self._config,
            )
            for p in self._log_paths
        ]
        if len(panels) <= 2:
            with Horizontal():
                yield from panels
        else:
            with Vertical():
                yield from panels
        yield Footer()

    def _get_focused_panel(self) -> ProjectPanel | None:
        """Get the currently focused panel, or first panel if none focused."""
        try:
            focused = self.app.focused
            if isinstance(focused, ProjectPanel):
                return focused
            panels = list(self.query(ProjectPanel))
            return panels[0] if panels else None
        except Exception:
            return None

    def action_reselect(self) -> None:
        from claude_audit.screens.project_select import ProjectSelectScreen
        self.app.pop_screen()

    def action_quit(self) -> None:
        self.app.exit()

    def action_focus_search(self) -> None:
        panel = self._get_focused_panel()
        if panel:
            panel.action_start_search()

    def action_focus_session(self) -> None:
        panel = self._get_focused_panel()
        if panel:
            panel.action_open_session_filter()

    def action_load_all(self) -> None:
        panel = self._get_focused_panel()
        if panel:
            panel.action_load_all()

    def action_page_up(self) -> None:
        panel = self._get_focused_panel()
        if panel:
            panel.action_load_more()

    def action_help(self) -> None:
        from claude_audit.widgets.help_overlay import HelpOverlay
        self.app.push_screen(HelpOverlay(context="main"))
