"""Unit tests for the log parser."""
from __future__ import annotations

from claude_audit.parser import parse_log_text, parse_log_file
from tests.fixtures import SAMPLE_LOG, make_audit_dir


def test_parse_log_text_count():
    entries = parse_log_text(SAMPLE_LOG)
    assert len(entries) == 3


def test_parse_log_text_fields():
    entries = parse_log_text(SAMPLE_LOG)
    e = entries[0]
    assert e.session_id == "aaaabbbb-1111-2222-3333-444455556666"
    assert e.directory == "/home/user/project-alpha"
    assert e.description == "Check git status"
    assert e.command == "git status"


def test_parse_log_text_multiple_sessions():
    entries = parse_log_text(SAMPLE_LOG)
    sessions = {e.session_id for e in entries}
    assert len(sessions) == 2


def test_parse_log_text_short_sid():
    entries = parse_log_text(SAMPLE_LOG)
    assert entries[0].short_sid == "aaaabbbb"


def test_parse_log_text_project():
    entries = parse_log_text(SAMPLE_LOG)
    assert entries[0].project == "project-alpha"


def test_parse_log_text_empty():
    assert parse_log_text("") == []


def test_parse_log_text_partial_entry_dropped():
    # Only a header line with no following desc/cmd — should be dropped
    partial = "[2026-04-06T01:00:00Z] [sid:aabbccdd-1234-5678-abcd-ef0123456789] [dir:/tmp]\n"
    assert parse_log_text(partial) == []


def test_parse_log_file():
    tmpdir, log_alpha, _ = make_audit_dir()
    try:
        entries, offset = parse_log_file(str(log_alpha))
        assert len(entries) == 3
        assert offset > 0
    finally:
        tmpdir.cleanup()


def test_parse_log_file_char_limit():
    tmpdir, log_alpha, _ = make_audit_dir()
    try:
        # With a very small limit, we may get fewer entries (last N chars)
        entries_all, _ = parse_log_file(str(log_alpha))
        entries_limited, _ = parse_log_file(str(log_alpha), char_limit=50)
        assert len(entries_limited) <= len(entries_all)
    finally:
        tmpdir.cleanup()


def test_parse_log_file_offset():
    tmpdir, log_alpha, _ = make_audit_dir()
    try:
        # Read once to get offset, then read again from offset — should get 0 new entries
        entries1, offset = parse_log_file(str(log_alpha))
        entries2, _ = parse_log_file(str(log_alpha), offset=offset)
        assert len(entries2) == 0
    finally:
        tmpdir.cleanup()
