"""Tests for scripts/audit_session.py, on fixture logs and transcripts.

    python3 -I tests/test_audit_session.py        (or: pytest tests/)
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HELPER = Path(__file__).resolve().parent.parent / "scripts" / "audit_session.py"
SID = "11111111-2222-3333-4444-555555555555"


def tool_use(tid, cmd, ts, desc="d"):
    return {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "content": [
        {"type": "text", "text": f"About to run {tid}."},
        {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": cmd, "description": desc}},
    ]}}


def result(tid, text, ts, err=False):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": err},
    ]}}


def run(tmp: Path, log_text: str, transcript: list, audit_dir_arg=None, cwd=None):
    audit = tmp / "audit"
    audit.mkdir(exist_ok=True)
    (audit / "proj.log").write_text(log_text)
    t = tmp / f"{SID}.jsonl"
    t.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in transcript) + "\n")
    r = subprocess.run([sys.executable, "-I", str(HELPER), "--sid", SID, "--transcript", str(t),
                        "--audit-dir", audit_dir_arg or str(audit)],
                       capture_output=True, text=True, cwd=cwd or tmp, check=True)
    return json.loads(r.stdout)


MULTI = "for f in a b; do\n\techo $f\ndone"


def test_both_log_formats_match():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        log = (
            # agent-audit: escaped, one line
            f"[2026-01-01T00:00:01Z] [sid:{SID}] [dir:/srv/app]\n> loop\n$ for f in a b; do\\n\\techo $f\\ndone\n\n"
            # the shipped hook: raw, many lines, a blank line inside the command
            f"[2026-01-01T00:00:02Z] [sid:{SID}] [dir:/srv/app]\n> raw\n$ echo one\n\necho two\n\n"
            # another session in the same file is ignored
            "[2026-01-01T00:00:03Z] [sid:other] [dir:/srv/app]\n> x\n$ ls\n\n"
        )
        tr = [
            tool_use("t1", MULTI, "2026-01-01T00:00:01.5Z"), result("t1", "a\nb", "2026-01-01T00:00:01.6Z"),
            tool_use("t2", "echo one\n\necho two", "2026-01-01T00:00:02.5Z"),
            result("t2", "one\ntwo", "2026-01-01T00:00:02.6Z"),
        ]
        out = run(tmp, log, tr)
        rows = {r["id"]: r for r in out["rows"]}
        assert out["stats"]["total"] == 2, out["stats"]
        assert all(r["audited"] and r["inTranscript"] for r in rows.values()), rows
        assert rows["t1"]["pretty"] == "for f in a b; do\n  echo $f\ndone"


def test_relative_audit_dir_and_junk_lines():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        log = f"[2026-01-01T00:00:01Z] [sid:{SID}] [dir:/srv/a]b]\n> x\n$ ls\n\n"
        tr = ["123", '"a string"', '{"type": "user", "message": "not a dict"}',
              tool_use("t1", "ls", "2026-01-01T00:00:01.5Z")]
        out = run(tmp, log, tr, audit_dir_arg="audit", cwd=tmp)
        assert out["stats"]["audited"] == 1, out
        assert out["rows"][0]["dir"] == "/srv/a]b"


def test_status_from_engine_texts_only():
    cases = {
        "PreToolUse:Bash hook error: GUARD: no": "blocked",
        "Error: PreToolUse:Bash hook error: GUARD: no": "blocked",
        "The user doesn't want to proceed with this tool use. The tool use was rejected": "blocked",
        "Permission for this action was denied by the Claude Code auto mode classifier.": "blocked",
        "Exit code 255\nuser@host: Permission denied (publickey).": "error",
        "Exit code 2\nls: cannot open directory x: Permission denied": "error",
        "Exit code 1\ngrep: no match for hook": "error",
        "<error>Command was aborted before completion</error>": "interrupted",
    }
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        tr = []
        for n, text in enumerate(cases):
            tr += [tool_use(f"t{n}", f"cmd{n}", "2026-01-01T00:00:01Z"),
                   result(f"t{n}", text, "2026-01-01T00:00:02Z", err=True)]
        out = run(tmp, "", tr)
        got = {r["id"]: r["status"] for r in out["rows"]}
        for n, want in enumerate(cases.values()):
            assert got[f"t{n}"] == want, (list(cases)[n], got[f"t{n}"], want)
        assert out["stats"]["errors"] == len(cases)


def test_gaps_and_control_characters():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        log = f"[2026-01-01T00:00:01Z] [sid:{SID}] [dir:/srv]\n> gone\n$ printf 'a\\nb'\n\n"
        tr = [tool_use("t1", "echo hi", "2026-01-01T00:00:05Z"),
              result("t1", "hi\x1b]52;c;ZXZpbA==\x07", "2026-01-01T00:00:06Z")]
        out = run(tmp, log, tr)
        rows = {r["description"]: r for r in out["rows"]}
        gone = rows["gone"]
        assert gone["asLogged"] and not gone["inTranscript"]
        assert gone["command"] == "printf 'a\\nb'"     # exactly as logged, never un-escaped
        assert gone["id"].startswith("audit-") and len(gone["id"]) == 18
        assert not rows["d"]["audited"]                 # ran but never reached the log
        assert "\x1b" not in rows["d"]["output"] and "\x07" not in rows["d"]["output"]


def test_raw_cr_ids_and_drawn_fields():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        sub = tmp / SID / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-a1.jsonl").write_text("")
        (sub / "agent-a1.meta.json").write_text(json.dumps({"agentType": "x\x1b[2Jy", "description": "z\u202ew"}))
        log = (
            # a legacy raw entry whose command holds a carriage return
            f"[2026-01-01T00:00:01Z] [sid:{SID}] [dir:/srv/\x1b]52;c;aGk=\x07x]\n> cr\n$ echo a\rb\n\n"
            # the same command twice in the same second, neither in the transcript
            f"[2026-01-01T00:00:02Z] [sid:{SID}] [dir:/srv]\n> twin\n$ ls\n\n"
            f"[2026-01-01T00:00:02Z] [sid:{SID}] [dir:/srv]\n> twin\n$ ls\n\n"
        )
        tr = [tool_use("t1", "echo a\rb", "2026-01-01T00:00:01.5Z")]
        out = run(tmp, log, tr)
        rows = {r["description"]: r for r in out["rows"] if r["description"] != "twin"}
        assert rows["cr"]["audited"] and rows["cr"]["inTranscript"], rows   # \r kept, so it matches
        assert "\x1b" not in rows["cr"]["dir"] and "\x07" not in rows["cr"]["dir"]
        twins = [r["id"] for r in out["rows"] if r["description"] == "twin"]
        assert len(twins) == 2 and twins[0] != twins[1], twins
        a = out["agents"]["a1"]
        assert "\x1b" not in a["type"] and "\u202e" not in a["description"], a


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
