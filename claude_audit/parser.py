"""
Parse Claude Code audit log entries.

Log format (one entry = 3 lines + blank line):
  [2026-04-06T01:22:38Z] [sid:00000000-...] [dir:/path/to/project]
  > description of what command does
  $ the actual command

"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

# Matches the header line of a log entry
_HEADER_RE = re.compile(
    r"^\[(?P<ts>[^\]]+)\]"
    r" \[sid:(?P<sid>[^\]]+)\]"
    r" \[dir:(?P<dir>[^\]]+)\]$"
)


@dataclass
class LogEntry:
    timestamp: datetime
    session_id: str
    directory: str
    description: str
    command: str

    @property
    def project(self) -> str:
        """Basename of the directory (same as the log filename stem)."""
        return self.directory.rstrip("/").rsplit("/", 1)[-1]

    @property
    def short_sid(self) -> str:
        """First 8 chars of session ID for compact display."""
        return self.session_id[:8]


def parse_log_text(text: str) -> list[LogEntry]:
    """
    Parse all complete log entries from a block of text.
    Incomplete trailing entries (truncated mid-entry) are silently dropped.
    """
    entries: list[LogEntry] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = _HEADER_RE.match(line)
        if m:
            # Need at least 2 more lines ("> desc" and "$ cmd")
            if i + 2 < len(lines):
                desc_line = lines[i + 1]
                cmd_line = lines[i + 2]
                description = desc_line.lstrip("> ") if desc_line.startswith(">") else desc_line
                command = cmd_line.lstrip("$ ") if cmd_line.startswith("$") else cmd_line
                try:
                    ts = datetime.fromisoformat(m.group("ts").replace("Z", "+00:00"))
                except ValueError:
                    ts = datetime.now(tz=timezone.utc)
                entries.append(LogEntry(
                    timestamp=ts,
                    session_id=m.group("sid"),
                    directory=m.group("dir"),
                    description=description,
                    command=command,
                ))
                i += 3
                continue
        i += 1
    return entries


def parse_log_file(path: str, offset: int = 0, char_limit: int | None = None) -> tuple[list[LogEntry], int]:
    """
    Read a log file from `offset` bytes, parse entries, return (entries, new_offset).
    If char_limit is set, reads only the last char_limit bytes from end of file (offset ignored).
    """
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        if char_limit is not None:
            # Seek to end, back up char_limit bytes
            f.seek(0, 2)
            size = f.tell()
            start = max(0, size - char_limit)
            f.seek(start)
            text = f.read()
            new_offset = size
        else:
            f.seek(offset)
            text = f.read()
            new_offset = offset + len(text.encode("utf-8", errors="replace"))
    entries = parse_log_text(text)
    return entries, new_offset
