"""
ProjectPanel — live-tailing log panel for a single project.
Owns its ProjectWatcher; releases it on unmount.
Auto-loads more history when scrolling near top.
"""
from __future__ import annotations

import os

from textual.app import ComposeResult
from textual.binding import Binding
from textual.reactive import reactive
from textual.widgets import Label, RichLog, Input
from textual.containers import Vertical, Horizontal
from textual.events import MouseScrollUp

from claude_audit.config import Config
from claude_audit.parser import LogEntry, parse_log_file, parse_log_text
from claude_audit.watcher import ProjectWatcher
from claude_audit.widgets.session_filter import SessionFilterOverlay


def _render_entry(entry: LogEntry, search: str = "") -> str:
    """Return a Rich markup string for one log entry."""
    ts = entry.timestamp.strftime("%H:%M:%S")
    sid = entry.short_sid
    highlight = search.lower()

    def hl(text: str) -> str:
        if not highlight:
            return text
        idx = text.lower().find(highlight)
        if idx == -1:
            return text
        return text[:idx] + f"[black on yellow]{text[idx:idx+len(highlight)]}[/]" + text[idx+len(highlight):]

    desc = hl(entry.description)
    cmd = hl(entry.command)
    return (
        f"[dim]{ts}[/dim] [cyan]{sid}[/cyan]\n"
        f"  [green]>[/green] {desc}\n"
        f"  [yellow]$[/yellow] {cmd}\n"
    )


class ProjectPanel(Vertical):
    """
    A self-contained panel for one project's audit log.
    Layout: header bar + optional search bar + RichLog body.
    """

    BINDINGS = [
        Binding("/", "start_search", "Search"),
        Binding("escape", "close_or_clear", "Clear/Close"),
        Binding("s", "open_session_filter", "Session filter"),
        Binding("page_up", "load_more", "Load more history"),
        Binding("home", "go_top", "Go to top"),
        Binding("A", "load_all", "Load ALL history"),
        Binding("?", "help", "Help", priority=True),
    ]

    DEFAULT_CSS = """
    ProjectPanel {
        border: round $primary;
        height: 1fr;
        min-width: 40;
    }
    ProjectPanel > #header {
        height: 1;
        background: $primary;
        padding: 0 1;
    }
    ProjectPanel > #header Label {
        color: $background;
        text-style: bold;
    }
    ProjectPanel > #search-input {
        height: 3;
        display: none;
        background: $surface-darken-1;
    }
    ProjectPanel > #search-input.visible {
        display: block;
    }
    ProjectPanel RichLog {
        height: 1fr;
        scrollbar-gutter: stable;
    }
    """

    search_query: reactive[str] = reactive("")
    _active_sessions: set[str]

    def __init__(self, project_name: str, log_path: str, config: Config) -> None:
        super().__init__()
        self._project_name = project_name
        self._log_path = log_path
        self._config = config
        self._watcher: ProjectWatcher | None = None
        self._all_entries: list[LogEntry] = []
        self._file_offset: int = 0
        self._loaded_chars: int = config.default_history_chars
        self._active_sessions = set()
        self._searching = False
        self._loading = False
        self._all_loaded = False
        self._file_size = self._get_file_size()

    # ── lifecycle ──────────────────────────────────────────────────────────

    def _get_file_size(self) -> int:
        try:
            return os.path.getsize(self._log_path)
        except OSError:
            return 0

    def on_mount(self) -> None:
        self._load_initial()
        self._watcher = ProjectWatcher(self._log_path, self._on_new_text)
        self._watcher.start()

    def on_unmount(self) -> None:
        if self._watcher:
            self._watcher.stop()
            self._watcher = None

    # ── compose ────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        with Horizontal(id="header"):
            yield Label(f" {self._project_name} ")
        yield Input(placeholder="search…", id="search-input")
        yield RichLog(highlight=False, markup=True, wrap=True, id="log")

    # ── initial load ───────────────────────────────────────────────────────

    def _load_initial(self) -> None:
        try:
            entries, self._file_offset = parse_log_file(
                self._log_path, char_limit=self._loaded_chars
            )
            self._all_entries = entries
            self._render_all()
        except OSError:
            pass

    # ── file watcher callback (background thread) ──────────────────────────

    def _on_new_text(self, new_text: str) -> None:
        self.app.call_from_thread(self._handle_new_text, new_text)

    def _handle_new_text(self, new_text: str) -> None:
        new_entries = parse_log_text(new_text)
        if not new_entries:
            return
        self._all_entries.extend(new_entries)
        # Append only visible new entries to avoid full re-render
        log = self.query_one("#log", RichLog)
        search = self.search_query.lower()
        for entry in new_entries:
            if self._entry_visible(entry, search):
                log.write(_render_entry(entry, search))
        self._update_header()

    # ── rendering ─────────────────────────────────────────────────────────

    def _entry_visible(self, entry: LogEntry, search: str) -> bool:
        if self._active_sessions and entry.session_id not in self._active_sessions:
            return False
        if search and search not in entry.description.lower() and search not in entry.command.lower():
            return False
        return True

    def _render_all(self) -> None:
        log = self.query_one("#log", RichLog)
        log.clear()
        search = self.search_query.lower()
        for entry in self._all_entries:
            if self._entry_visible(entry, search):
                log.write(_render_entry(entry, search))
        self._update_header()

    def _update_header(self) -> None:
        sessions = {e.session_id for e in self._all_entries}
        label = self.query_one("#header Label", Label)
        sess_text = f"{len(sessions)} sess"
        entries_text = f"{len(self._all_entries)} cmds"
        status = "✓ all" if self._all_loaded else f"{self._loaded_chars // 1000}k"
        label.update(f" {self._project_name}  [{entries_text} | {sess_text} | {status}] ")

    # ── actions ───────────────────────────────────────────────────────────

    def action_start_search(self) -> None:
        self._searching = True
        bar = self.query_one("#search-input", Input)
        bar.add_class("visible")
        bar.focus()

    def action_close_or_clear(self) -> None:
        if self._searching:
            self._searching = False
            bar = self.query_one("#search-input", Input)
            bar.remove_class("visible")
            bar.value = ""
            self.search_query = ""
            self._render_all()
        else:
            self.remove()  # removes panel from DOM, on_unmount fires → watcher stopped

    def action_open_session_filter(self) -> None:
        self.app.push_screen(
            SessionFilterOverlay(self._all_entries, self._active_sessions),
        )

    def action_load_more(self) -> None:
        self._loaded_chars += self._config.history_load_step_chars
        try:
            entries, self._file_offset = parse_log_file(
                self._log_path, char_limit=self._loaded_chars
            )
            self._all_entries = entries
            self._render_all()
        except OSError:
            pass

    def action_load_all(self) -> None:
        """Load entire log file history (all sessions)."""
        if self._all_loaded:
            return
        try:
            entries, self._file_offset = parse_log_file(
                self._log_path, char_limit=None
            )
            self._all_entries = entries
            self._loaded_chars = self._file_size
            self._all_loaded = True
            self._render_all()
            self.notify(f"Loaded all history: {len(entries)} entries")
        except OSError:
            pass

    def action_go_top(self) -> None:
        """Load all history and scroll to top."""
        self.action_load_all()
        try:
            log = self.query_one("#log", RichLog)
            log.scroll_home()
        except Exception:
            pass

    def action_help(self) -> None:
        from claude_audit.widgets.help_overlay import HelpOverlay
        self.app.push_screen(HelpOverlay(context="panel"))

    # ── input handler ─────────────────────────────────────────────────────

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search-input":
            self.search_query = event.value
            self._render_all()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search-input":
            self.focus()

    # ── session filter message ─────────────────────────────────────────────

    def on_session_filter_overlay_applied(self, message: SessionFilterOverlay.Applied) -> None:
        self._active_sessions = message.selected
        self._render_all()

    # ── auto-load on scroll ────────────────────────────────────────────────

    def on_rich_log_scroll_up(self) -> None:
        """Called when RichLog scrolls up - check if we need to load more."""
        self._check_auto_load()

    def on_mouse_scroll_up(self, _event: MouseScrollUp) -> None:
        """Detect scroll up events to auto-load history."""
        self._check_auto_load()

    def _check_auto_load(self) -> None:
        """Load more history if scrolled near top and more data available."""
        if self._loading or self._all_loaded:
            return

        try:
            log = self.query_one("#log", RichLog)
            if log.scroll_y <= 5:
                self._auto_load_more()
        except Exception:
            pass

    def _auto_load_more(self) -> None:
        """Automatically load more history when near top."""
        if self._all_loaded or self._loading:
            return

        self._loading = True
        old_count = len(self._all_entries)
        self._loaded_chars += self._config.history_load_step_chars

        if self._loaded_chars >= self._file_size:
            self._all_loaded = True

        try:
            entries, self._file_offset = parse_log_file(
                self._log_path, char_limit=self._loaded_chars
            )
            self._all_entries = entries
            new_count = len(self._all_entries)

            if new_count == old_count:
                self._all_loaded = True
            else:
                self._render_all()
                self._update_header()
        except OSError:
            pass
        finally:
            self._loading = False
