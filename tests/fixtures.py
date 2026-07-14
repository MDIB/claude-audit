"""Shared test fixtures — fake audit log files."""
from __future__ import annotations

import tempfile
import textwrap
from pathlib import Path

SAMPLE_LOG = textwrap.dedent("""\
    [2026-04-06T01:00:00Z] [sid:aaaabbbb-1111-2222-3333-444455556666] [dir:/home/user/project-alpha]
    > Check git status
    $ git status

    [2026-04-06T01:00:05Z] [sid:aaaabbbb-1111-2222-3333-444455556666] [dir:/home/user/project-alpha]
    > List files
    $ ls -la

    [2026-04-06T01:00:10Z] [sid:ccccdddd-5555-6666-7777-888899990000] [dir:/home/user/project-alpha]
    > Run tests
    $ pytest tests/

""")

SAMPLE_LOG_2 = textwrap.dedent("""\
    [2026-04-06T02:00:00Z] [sid:eeeeeeee-1111-2222-3333-ffffffffffff] [dir:/home/user/project-beta]
    > Deploy service
    $ docker compose up -d

""")


def make_audit_dir() -> tuple[tempfile.TemporaryDirectory, Path, Path]:
    """
    Create a temp audit dir with two project log files.
    Returns (tmpdir, log_alpha_path, log_beta_path).
    Caller must call tmpdir.cleanup() after use.
    """
    tmpdir = tempfile.TemporaryDirectory()
    audit_dir = Path(tmpdir.name)
    log_alpha = audit_dir / "project-alpha.log"
    log_beta = audit_dir / "project-beta.log"
    log_alpha.write_text(SAMPLE_LOG)
    log_beta.write_text(SAMPLE_LOG_2)
    return tmpdir, log_alpha, log_beta
