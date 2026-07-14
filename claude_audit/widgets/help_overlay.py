"""Contextual help overlay — press ? on any screen."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import ModalScreen
from textual.widgets import DataTable, Label, Static
from textual.containers import Vertical

HELP_SECTIONS: dict[str, dict[str, list[tuple[str, str]]]] = {
    "project_select": {
        "Navigation": [
            ("↑/↓", "Move selection"),
            ("Space", "Toggle project selection"),
            ("Enter", "Open selected projects"),
        ],
        "Selection": [
            ("a", "Select / deselect all"),
            ("A", "Toggle show ALL projects (inc. old)"),
        ],
        "General": [
            ("r", "Refresh project list"),
            ("?", "Toggle this help"),
            ("q", "Quit"),
        ],
    },
    "main": {
        "Panel Controls": [
            ("/", "Search/filter entries"),
            ("s", "Filter by session"),
            ("PgUp", "Load more history"),
            ("A", "Load ALL history"),
            ("Esc", "Clear search / close panel"),
        ],
        "Navigation": [
            ("Tab", "Switch between panels"),
            ("r", "Re-select projects"),
        ],
        "General": [
            ("?", "Toggle this help"),
            ("q", "Quit"),
        ],
    },
    "panel": {
        "Search & Filter": [
            ("/", "Enter search mode"),
            ("s", "Open session filter"),
            ("Esc", "Clear search / close"),
        ],
        "History": [
            ("PgUp", "Load more history (+50k chars)"),
            ("A", "Load ALL history (entire log)"),
        ],
        "General": [
            ("?", "Toggle this help"),
        ],
    },
    "session_filter": {
        "Selection": [
            ("↑/↓", "Move cursor"),
            ("Space", "Toggle session"),
            ("a", "Select / deselect all"),
        ],
        "Actions": [
            ("Enter", "Apply filter"),
            ("Esc", "Cancel"),
        ],
    },
}


class HelpOverlay(ModalScreen):
    """Full-screen contextual help. Push onto screen stack, pop with Escape or ?."""

    BINDINGS = [
        Binding("escape", "dismiss", "Close"),
        Binding("?", "dismiss", "Close", priority=True),
    ]

    DEFAULT_CSS = """
    HelpOverlay {
        align: center middle;
    }
    HelpOverlay > Vertical {
        width: 68;
        height: auto;
        max-height: 85%;
        background: $surface;
        border: round $primary;
        padding: 1 2;
    }
    HelpOverlay Label#title {
        text-style: bold;
        color: $accent;
        margin-bottom: 1;
        text-align: center;
        width: 100%;
    }
    HelpOverlay Label.section {
        text-style: bold;
        color: $secondary;
        margin-top: 1;
    }
    HelpOverlay DataTable {
        height: auto;
        margin-bottom: 1;
    }
    HelpOverlay Label#footer {
        color: $text-muted;
        text-align: center;
        width: 100%;
    }
    """

    def __init__(self, context: str = "main") -> None:
        super().__init__()
        self._help_context = context

    def compose(self) -> ComposeResult:
        sections = HELP_SECTIONS.get(self._help_context, HELP_SECTIONS.get("main", {}))

        with Vertical():
            yield Label("claude-audit  —  Keyboard Shortcuts", id="title")

            for section_name, bindings in sections.items():
                yield Label(f"  {section_name}", classes="section")
                table = DataTable(show_header=False, cursor_type="none")
                table.add_columns("Key", "Action")
                for key, desc in bindings:
                    table.add_row(f"[bold cyan]{key:>8}[/]", desc)
                yield table

            yield Label("[dim]Press Escape or ? to close[/dim]", id="footer")
