"""Session filter modal — lets the user pick which sessions to show in a panel."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Footer, Label, SelectionList
from textual.widgets.selection_list import Selection
from textual.containers import Vertical

from claude_audit.parser import LogEntry


class SessionFilterOverlay(ModalScreen):
    """
    Modal checkbox list of sessions found in a project's log.
    Posts SessionFilterOverlay.Applied on confirm.
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("enter", "apply", "Apply filter"),
        Binding("a", "toggle_all", "Select/deselect all"),
    ]

    DEFAULT_CSS = """
    SessionFilterOverlay {
        align: center middle;
    }
    SessionFilterOverlay > Vertical {
        width: 60;
        height: auto;
        max-height: 70%;
        background: $surface;
        border: round $accent;
        padding: 1 2;
    }
    SessionFilterOverlay Label#title {
        text-style: bold;
        color: $accent;
        margin-bottom: 1;
    }
    SessionFilterOverlay SelectionList {
        height: auto;
        max-height: 20;
    }
    """

    class Applied(Message):
        """Posted when the user confirms. selected is a set of session_ids (empty = show all)."""
        def __init__(self, selected: set[str]) -> None:
            super().__init__()
            self.selected = selected

    class Cancelled(Message):
        pass

    def __init__(self, entries: list[LogEntry], active_sessions: set[str]) -> None:
        super().__init__()
        self._entries = entries
        self._active_sessions = active_sessions

    def compose(self) -> ComposeResult:
        # Count entries per session
        counts: dict[str, int] = {}
        for e in self._entries:
            counts[e.session_id] = counts.get(e.session_id, 0) + 1

        # Sort by count desc
        sessions = sorted(counts.keys(), key=lambda s: -counts[s])

        selections = [
            Selection(
                f"{sid[:8]}…  ({counts[sid]} cmds)",
                sid,
                initial_state=(not self._active_sessions or sid in self._active_sessions),
            )
            for sid in sessions
        ]

        with Vertical():
            yield Label("Filter sessions  (Space=toggle, Enter=apply, a=all, Esc=cancel)", id="title")
            yield SelectionList(*selections, id="session_list")

    def action_apply(self) -> None:
        sel_list = self.query_one("#session_list", SelectionList)
        selected = set(sel_list.selected)
        self.post_message(self.Applied(selected))
        self.dismiss()

    def action_cancel(self) -> None:
        self.post_message(self.Cancelled())
        self.dismiss()

    def action_toggle_all(self) -> None:
        sel_list = self.query_one("#session_list", SelectionList)
        if len(sel_list.selected) == sel_list.option_count:
            sel_list.deselect_all()
        else:
            sel_list.select_all()
