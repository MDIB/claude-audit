"""claude-audit — entry point."""
from __future__ import annotations

from textual.app import App

from claude_audit.config import load_config
from claude_audit.screens.project_select import ProjectSelectScreen


class ClaudeAuditApp(App):
    """Real-time TUI monitor for Claude Code audit logs."""

    TITLE = "claude-audit"
    SUB_TITLE = "Claude Code command monitor"

    CSS = """
    Screen {
        background: $background;
    }
    """

    def on_mount(self) -> None:
        # _test_config lets tests inject a Config and skip the real
        # audit-dir scan; production path loads the user's config.yaml.
        config = getattr(self, "_test_config", None) or load_config()
        self.push_screen(ProjectSelectScreen(config))


def main() -> None:
    app = ClaudeAuditApp()
    app.run()


if __name__ == "__main__":
    main()
