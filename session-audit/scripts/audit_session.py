#!/usr/bin/env python3
"""audit_session.py — one session's audit trail, joined with its transcript.

    python3 -I audit_session.py --sid <session-id> --transcript <path.jsonl> [--audit-dir DIR]

The audit directory defaults to $PI_AUDIT_DIR, else ~/.claude/audit: the same variable the
audit writer (agent-audit) reads, so both agree when it is moved.

Prints one JSON object on stdout:

    {"sid": ..., "rows": [Row, ...], "stats": {...}, "agents": {...}}

Every row is one Bash command, newest first. The audit log (~/.claude/audit/*.log,
written by agent-audit) is the source of truth for *what ran*; the transcript adds
*why* (the text the model wrote just before the call), the tool_use id, which agent
ran it, and how it ended. A Bash call that appears in the transcript but never
reached the audit log is kept and flagged `audited: false`, because a gap in the
audit trail is itself a finding.

Read-only. Python stdlib only. Run with -I so nothing on the cwd's path is imported.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# -I keeps the cwd and user site off sys.path; the mod's own folder is added on purpose.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bash_pretty import pretty  # noqa: E402

HEADER_RE = re.compile(r"^\[(?P<ts>[^\]]+)\] \[sid:(?P<sid>[^\]]+)\] \[dir:(?P<dir>.*)\]$")
# C0/C1 controls (not \n \t) and the bidi overrides that can make drawn text read differently.
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
WHY_MAX = 2400
OUT_MAX = 1600
MATCH_WINDOW_S = 300


def sanitise(raw: str) -> str:
    """Exactly agent-audit's escaping, so transcript commands compare equal to logged ones."""
    out = []
    for ch in raw:
        if ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append("\\x%02x" % ord(ch))
        else:
            out.append(ch)
    return "".join(out)


def parse_ts(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def iso(t: float | None) -> str | None:
    if t is None:
        return None
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── audit log ────────────────────────────────────────────────────────────────

def read_audit(audit_dir: Path, sid: str) -> list[dict]:
    """Every entry of this session, from logs in either writer's format.

    Both current writers (agent-audit, and this repository's scripts/audit-bash.sh) put
    each field on one line, newlines escaped as `\\n`. Logs written by earlier versions
    of audit-bash.sh hold the command raw, so one entry can span many lines; those are
    read too: an entry runs from its header to the next header (any session's) or the end
    of the file. Such a raw log is ambiguous by nature (a command containing a line that
    looks like a header splits the entry), which is why the writers now escape.
    """
    needle = f"[sid:{sid}]"
    files = sorted(str(p) for p in audit_dir.resolve().glob("*.log"))
    if not files:
        return []
    # grep only narrows down which files to read; -Z so a path may hold any character.
    r = subprocess.run(["grep", "-l", "-Z", "-F", "--", needle, *files],
                       capture_output=True, timeout=20)
    if r.returncode > 1:  # 0 found, 1 none found, 2 error
        raise RuntimeError(f"grep failed: {r.stderr.decode(errors='replace').strip()[:200]}")
    entries: list[dict] = []
    for path in filter(None, r.stdout.decode(errors="replace").split("\0")):
        with open(path, errors="replace", newline="") as fh:  # a raw \r stays a \r
            lines = fh.read().split("\n")
        i = 0
        while i < len(lines):
            m = HEADER_RE.match(lines[i])
            if not m or m.group("sid") != sid:
                i += 1
                continue
            j = i + 1
            while j < len(lines) and not HEADER_RE.match(lines[j]):
                j += 1
            entry = parse_entry(lines[i + 1:j])
            if entry:
                entry.update(t=parse_ts(m.group("ts")), dir=m.group("dir"), log=Path(path).stem)
                entries.append(entry)
            i = j
    entries.sort(key=lambda e: e["t"] or 0)
    return entries


def parse_entry(body: list[str]) -> dict | None:
    """`> description` (maybe several lines), then `$ command` (maybe several lines)."""
    while body and body[-1] == "":
        body = body[:-1]  # the blank line that ends an entry
    try:
        k = next(n for n, line in enumerate(body) if line.startswith("$ "))
    except StopIteration:
        return None
    if not body or not body[0].startswith(">"):
        return None
    description = "\n".join(body[:k])[1:].lstrip(" ") or "(no description)"
    command = "\n".join(body[k:])[2:]
    return {"description": description, "logged": command}


# ── transcript ───────────────────────────────────────────────────────────────

def block_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                parts.append(b.get("text", ""))
            elif isinstance(b, str):
                parts.append(b)
        return "\n".join(parts)
    return ""


def read_transcript(path: Path, agent: str | None) -> tuple[list[dict], dict[str, dict]]:
    """Bash tool_uses with the prose that led up to each, and every tool_result by id."""
    calls: list[dict] = []
    results: dict[str, dict] = {}
    seen: set[str] = set()
    lead: list[str] = []  # assistant prose since the previous tool_use
    last_said = ""  # the most recent prose at all, for calls with none of their own
    first_prompt = None
    try:
        fh = path.open(errors="replace")
    except OSError:
        return calls, results
    with fh:
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or not isinstance(d.get("message", {}), (dict, type(None))):
                continue
            typ = d.get("type")
            if typ not in ("assistant", "user"):
                continue  # api-request-blob and friends duplicate rows
            msg = d.get("message") or {}
            content = msg.get("content")
            t = parse_ts(d.get("timestamp"))
            if typ == "user":
                if isinstance(content, str):
                    if first_prompt is None:
                        first_prompt = content
                    if not d.get("isMeta"):
                        lead = []
                    continue
                for b in content or []:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_result":
                        results[b.get("tool_use_id", "")] = {
                            "isError": bool(b.get("is_error")),
                            "text": block_text(b.get("content")),
                            "t": t,
                        }
                    elif b.get("type") == "text" and first_prompt is None:
                        first_prompt = b.get("text")
                continue
            for b in content or []:
                if not isinstance(b, dict):
                    continue
                bt = b.get("type")
                if bt == "text" and b.get("text", "").strip():
                    lead.append(b["text"].strip())
                    last_said = b["text"].strip()
                elif bt == "thinking" and b.get("thinking", "").strip():
                    lead.append("(thinking) " + b["thinking"].strip())
                elif bt == "tool_use":
                    tid = b.get("id", "")
                    if b.get("name") == "Bash" and tid not in seen:
                        seen.add(tid)
                        inp = b.get("input") or {}
                        why = "\n\n".join(lead)
                        earlier = "" if why else last_said[-WHY_MAX:]
                        if len(why) > WHY_MAX:
                            why = "…" + why[-WHY_MAX:]
                        calls.append({
                            "toolUseId": tid,
                            "command": str(inp.get("command") or ""),
                            "description": str(inp.get("description") or ""),
                            "background": bool(inp.get("run_in_background")),
                            "t": t,
                            "why": why,
                            "earlier": earlier,
                            "agent": agent,
                        })
                    # Parallel calls in one message share the prose before them, so the
                    # lead resets only once the message's tool_uses are done (next row).
            if any(isinstance(b, dict) and b.get("type") == "tool_use" for b in content or []):
                lead = []
    return calls, results


def read_agents(transcript: Path) -> tuple[dict[str, dict], list[tuple[Path, str]]]:
    folder = transcript.with_suffix("") / "subagents"
    agents: dict[str, dict] = {}
    files: list[tuple[Path, str]] = []
    if not folder.is_dir():
        return agents, files
    for f in sorted(folder.glob("agent-*.jsonl")):
        aid = f.stem.removeprefix("agent-")
        meta = {}
        try:
            meta = json.loads(f.with_suffix(".meta.json").read_text())
        except (OSError, ValueError):
            pass
        agents[aid] = {
            "id": aid,
            "type": meta.get("agentType") or "agent",
            "description": meta.get("description") or "",
        }
        files.append((f, aid))
    return agents, files


# ── join ─────────────────────────────────────────────────────────────────────

# Exact prefixes the engine writes; anything else is the command's own failure. Matching on
# words like "permission" would misfile `ssh: Permission denied (publickey)` as a block.
BLOCKED_RE = re.compile(
    r"^(Error: )?("
    r"PreToolUse:\w+ hook error:"                       # a settings hook denied it
    r"|The user doesn't want to proceed with this tool use"  # the person said no
    r"|Permission for this action was denied"           # auto mode's classifier
    r"|This command requires approval"                  # denied where nobody could be asked
    r")"
)
INTERRUPTED_RE = re.compile(r"^(Error: )?(<error>)?(Command was aborted|\[Request interrupted)")


def status_of(res: dict | None) -> str:
    if res is None:
        return "pending"
    if not res["isError"]:
        return "ok"
    head = res["text"].lstrip()[:200]
    if BLOCKED_RE.match(head):
        return "blocked"
    if INTERRUPTED_RE.match(head):
        return "interrupted"
    return "error"


def build(sid: str, transcript: Path | None, audit_dir: Path) -> dict:
    audit = read_audit(audit_dir, sid)
    calls: list[dict] = []
    results: dict[str, dict] = {}
    agents: dict[str, dict] = {}
    if transcript and transcript.is_file():
        c, r = read_transcript(transcript, None)
        calls += c
        results.update(r)
        agents, files = read_agents(transcript)
        for f, aid in files:
            c, r = read_transcript(f, aid)
            calls += c
            results.update(r)
    calls.sort(key=lambda c: c["t"] or 0)

    # Pair each audit entry with the nearest-in-time unclaimed transcript call whose
    # command is byte-identical after agent-audit's escaping.
    by_cmd: dict[str, list[dict]] = {}
    for c in calls:
        # agent-audit escapes control characters; the shipped hook writes them raw.
        for key in {sanitise(c["command"]), c["command"].rstrip("\n")}:
            by_cmd.setdefault(key, []).append(c)
    rows = []
    seen_keys: dict[tuple, int] = {}
    for n, a in enumerate(audit):
        key = (a["t"], a["logged"])
        a["occurrence"] = seen_keys.get(key, 0)
        seen_keys[key] = a["occurrence"] + 1
        best = None
        for c in by_cmd.get(a["logged"], []):
            if c.get("_claimed"):
                continue
            if a["t"] is not None and c["t"] is not None and abs(a["t"] - c["t"]) > MATCH_WINDOW_S:
                continue
            if best is None or abs((c["t"] or 0) - (a["t"] or 0)) < abs((best["t"] or 0) - (a["t"] or 0)):
                best = c
        if best:
            best["_claimed"] = True
        rows.append(make_row(n, a, best, results))
    for c in calls:
        if not c.get("_claimed"):
            rows.append(make_row(None, None, c, results))

    rows.sort(key=lambda r: r["_t"], reverse=True)
    for r in rows:
        del r["_t"]
        # Text that is only drawn loses terminal control sequences (an output holding
        # ESC ] 52 could otherwise write the clipboard). `command` stays exact for Copy.
        for k in ("pretty", "description", "why", "earlier", "output", "dir", "log", "agent"):
            if r[k]:
                r[k] = CONTROL_RE.sub("", r[k])
    for a in agents.values():
        for k in ("id", "type", "description"):
            a[k] = CONTROL_RE.sub("", str(a[k]))
    stats = {
        "total": len(rows),
        "audited": sum(1 for r in rows if r["audited"]),
        "unaudited": sum(1 for r in rows if not r["audited"]),
        "errors": sum(1 for r in rows if r["status"] in ("error", "blocked", "interrupted")),
        "agents": len({r["agent"] for r in rows if r["agent"]}),
    }
    return {"sid": sid, "rows": rows, "stats": stats, "agents": agents}


def make_row(n: int | None, a: dict | None, c: dict | None, results: dict) -> dict:
    res = results.get(c["toolUseId"]) if c else None
    out = (res or {}).get("text", "")
    t = (a or {}).get("t") or (c or {}).get("t") or 0
    return {
        # Content-derived, so a thread stays on its command after a rewind shifts positions.
        "id": (c or {}).get("toolUseId")
        or "audit-" + hashlib.sha1(
            f"{(a or {}).get('t')}|{(a or {}).get('occurrence')}|{(a or {}).get('logged')}".encode()
        ).hexdigest()[:12],
        "toolUseId": (c or {}).get("toolUseId"),
        "at": iso(t),
        "dir": (a or {}).get("dir") or "",
        "log": (a or {}).get("log"),
        "description": (a or {}).get("description") or (c or {}).get("description") or "(no description)",
        # A row only in the audit log is shown exactly as logged: the writer escapes newlines
        # as \n but leaves a literal backslash alone, so un-escaping could show a command
        # that never ran. Such rows are not reformatted either.
        "command": c["command"] if c else (a["logged"] if a else ""),
        "pretty": pretty(c["command"]) if c else (a["logged"] if a else ""),
        "asLogged": c is None,
        "agent": (c or {}).get("agent"),
        "background": bool((c or {}).get("background")),
        "why": (c or {}).get("why") or "",
        "earlier": (c or {}).get("earlier") or "",
        "audited": a is not None,
        "inTranscript": c is not None,
        "status": status_of(res) if c else "unknown",
        "output": out[:OUT_MAX] + ("…" if len(out) > OUT_MAX else ""),
        "outputLines": out.count("\n") + 1 if out else 0,
        "_t": t,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sid", required=True)
    ap.add_argument("--transcript", default="")
    ap.add_argument("--audit-dir", default=os.environ.get("PI_AUDIT_DIR", str(Path.home() / ".claude" / "audit")))
    args = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9:_-]{1,128}", args.sid):
        print(json.dumps({"error": "bad session id"}))
        return 2
    try:
        data = build(args.sid, Path(args.transcript) if args.transcript else None, Path(args.audit_dir).expanduser())
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"[:300]}))
        return 1
    json.dump(data, sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
