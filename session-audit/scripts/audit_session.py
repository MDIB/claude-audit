#!/usr/bin/env python3
"""audit_session.py — one session's audit trail, joined with its transcript.

    python3 -I audit_session.py --sid <session-id> --transcript <path.jsonl> [--audit-dir DIR]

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

HEADER_RE = re.compile(r"^\[(?P<ts>[^\]]+)\] \[sid:(?P<sid>[^\]]+)\] \[dir:(?P<dir>[^\]]*)\]$")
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


def unescape(logged: str) -> str:
    """Best-effort reverse of sanitise, for display of audit-only rows."""
    return re.sub(
        r"\\(n|t|r|x[0-9a-f]{2})",
        lambda m: {"n": "\n", "t": "\t", "r": "\r"}.get(m.group(1)) or chr(int(m.group(1)[1:], 16)),
        logged,
    )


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
    """grep is ~50x faster than Python over a few hundred MB of logs; fall back if absent."""
    needle = f"[sid:{sid}]"
    files = sorted(str(p) for p in audit_dir.glob("*.log"))
    if not files:
        return []
    text = ""
    try:
        r = subprocess.run(
            ["grep", "-F", "-A2", "--no-group-separator", "-H", "--", needle, *files],
            capture_output=True, text=True, errors="replace", timeout=20,
        )
        text = r.stdout
        prefixed = True
    except (OSError, subprocess.TimeoutExpired):
        prefixed = False
        chunks = []
        for f in files:
            try:
                lines = Path(f).read_text(errors="replace").splitlines()
            except OSError:
                continue
            for i, line in enumerate(lines):
                if needle in line:
                    chunks.extend(f"{f}:{l}" for l in lines[i:i + 3])
        text = "\n".join(chunks)
        prefixed = True

    entries: list[dict] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        path, body = split_grep_line(lines[i]) if prefixed else ("", lines[i])
        m = HEADER_RE.match(body)
        if m and m.group("sid") == sid and i + 2 < len(lines):
            _, desc = split_grep_line(lines[i + 1])
            _, cmd = split_grep_line(lines[i + 2])
            if desc.startswith("> ") and cmd.startswith("$ "):
                entries.append({
                    "t": parse_ts(m.group("ts")),
                    "dir": m.group("dir"),
                    "description": desc[2:],
                    "logged": cmd[2:],
                    "log": Path(path).stem,
                })
                i += 3
                continue
        i += 1
    entries.sort(key=lambda e: e["t"] or 0)
    return entries


def split_grep_line(line: str) -> tuple[str, str]:
    """grep -H prints `path:line` for matches and `path-line` for context lines."""
    m = re.match(r"^(/[^:\n]*?\.log)[:-](.*)$", line)
    return (m.group(1), m.group(2)) if m else ("", line)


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

def status_of(res: dict | None) -> str:
    if res is None:
        return "pending"
    if not res["isError"]:
        return "ok"
    head = res["text"][:400].lower()
    if re.search(r"pretooluse|hook|denied|blocked|permission", head):
        return "blocked"
    if "interrupted" in head:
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
        by_cmd.setdefault(sanitise(c["command"]), []).append(c)
    rows = []
    for n, a in enumerate(audit):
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
    stats = {
        "total": len(rows),
        "audited": sum(1 for r in rows if r["audited"]),
        "unaudited": sum(1 for r in rows if not r["audited"]),
        "errors": sum(1 for r in rows if r["status"] in ("error", "blocked")),
        "agents": len({r["agent"] for r in rows if r["agent"]}),
    }
    return {"sid": sid, "rows": rows, "stats": stats, "agents": agents}


def make_row(n: int | None, a: dict | None, c: dict | None, results: dict) -> dict:
    res = results.get(c["toolUseId"]) if c else None
    out = (res or {}).get("text", "")
    t = (a or {}).get("t") or (c or {}).get("t") or 0
    return {
        "id": (c or {}).get("toolUseId") or f"audit-{n}",
        "toolUseId": (c or {}).get("toolUseId"),
        "at": iso(t),
        "dir": (a or {}).get("dir") or "",
        "log": (a or {}).get("log"),
        "description": (a or {}).get("description") or (c or {}).get("description") or "(no description)",
        "command": c["command"] if c else unescape(a["logged"] if a else ""),
        "pretty": pretty(c["command"] if c else unescape(a["logged"] if a else "")),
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
    data = build(args.sid, Path(args.transcript) if args.transcript else None, Path(args.audit_dir).expanduser())
    json.dump(data, sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
