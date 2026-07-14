"""
Integration tests for the TUI using Textual's built-in Pilot API.
Each test spins up the real app against a temp audit directory.
"""
from __future__ import annotations

import pytest
from textual.widgets import SelectionList, Label

from claude_audit.config import Config
from claude_audit.main import ClaudeAuditApp
from claude_audit.screens.project_select import ProjectSelectScreen
from claude_audit.screens.main_screen import MainScreen
from claude_audit.widgets.help_overlay import HelpOverlay
from tests.fixtures import make_audit_dir


def _make_config(audit_dir: str) -> Config:
    return Config(
        audit_dir=audit_dir,
        active_threshold_minutes=9999,  # all projects "active"
        default_history_chars=2000,
        history_load_step_chars=2000,
    )


def _make_app(config: Config) -> ClaudeAuditApp:
    """App with the test config injected, so on_mount never scans the real audit dir."""
    app = ClaudeAuditApp()
    app._test_config = config
    return app


@pytest.mark.asyncio
async def test_project_select_screen_shows_projects():
    """ProjectSelectScreen lists all log files in the audit dir."""
    tmpdir, log_alpha, log_beta = make_audit_dir()
    try:
        app = _make_app(_make_config(tmpdir.name))

        async with app.run_test(size=(120, 40)) as pilot:
            # Patch config after mount by pushing our screen directly
            await app.push_screen(ProjectSelectScreen(_make_config(tmpdir.name)))
            await pilot.pause()

            sel = app.screen.query_one("#project_list", SelectionList)
            # Textual 8.x: _options is a list (was a dict in older versions)
            labels = [str(opt.prompt) for opt in sel._options]
            assert any("project-alpha" in l for l in labels)
            assert any("project-beta" in l for l in labels)
    finally:
        tmpdir.cleanup()


@pytest.mark.asyncio
async def test_enter_advances_to_main_screen():
    """Pressing Enter on ProjectSelectScreen pushes MainScreen."""
    tmpdir, _, _ = make_audit_dir()
    try:
        config = _make_config(tmpdir.name)
        app = _make_app(config)

        async with app.run_test(size=(120, 40)) as pilot:
            await app.push_screen(ProjectSelectScreen(config))
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()

            assert isinstance(app.screen, MainScreen)
    finally:
        tmpdir.cleanup()


@pytest.mark.asyncio
async def test_help_overlay_opens_with_question_mark():
    """Pressing ? on ProjectSelectScreen opens HelpOverlay."""
    tmpdir, _, _ = make_audit_dir()
    try:
        config = _make_config(tmpdir.name)
        app = _make_app(config)

        async with app.run_test(size=(120, 40)) as pilot:
            await app.push_screen(ProjectSelectScreen(config))
            await pilot.pause()
            await pilot.press("?")
            await pilot.pause()

            assert isinstance(app.screen, HelpOverlay)
    finally:
        tmpdir.cleanup()


@pytest.mark.asyncio
async def test_help_overlay_closes_with_escape():
    """Pressing Escape on HelpOverlay returns to previous screen."""
    tmpdir, _, _ = make_audit_dir()
    try:
        config = _make_config(tmpdir.name)
        app = _make_app(config)

        async with app.run_test(size=(120, 40)) as pilot:
            await app.push_screen(ProjectSelectScreen(config))
            await pilot.pause()
            await pilot.press("?")
            await pilot.pause()
            assert isinstance(app.screen, HelpOverlay)

            await pilot.press("escape")
            await pilot.pause()
            assert isinstance(app.screen, ProjectSelectScreen)
    finally:
        tmpdir.cleanup()


@pytest.mark.asyncio
async def test_main_screen_has_panels():
    """MainScreen creates one ProjectPanel per selected project."""
    tmpdir, log_alpha, log_beta = make_audit_dir()
    try:
        config = _make_config(tmpdir.name)
        app = _make_app(config)

        async with app.run_test(size=(120, 40)) as pilot:
            await app.push_screen(
                MainScreen([str(log_alpha), str(log_beta)], config)
            )
            await pilot.pause()

            from claude_audit.widgets.project_panel import ProjectPanel
            panels = app.screen.query(ProjectPanel)
            assert len(panels) == 2
    finally:
        tmpdir.cleanup()


@pytest.mark.asyncio
async def test_r_on_main_screen_returns_to_select():
    """Pressing r on MainScreen pops back to ProjectSelectScreen."""
    tmpdir, log_alpha, _ = make_audit_dir()
    try:
        config = _make_config(tmpdir.name)
        app = _make_app(config)

        async with app.run_test(size=(120, 40)) as pilot:
            await app.push_screen(ProjectSelectScreen(config))
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, MainScreen)

            await pilot.press("r")
            await pilot.pause()
            assert isinstance(app.screen, ProjectSelectScreen)
    finally:
        tmpdir.cleanup()
