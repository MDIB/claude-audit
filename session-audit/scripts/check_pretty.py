#!/usr/bin/env python3
"""check_pretty.py — prove bash_pretty changes layout only, never meaning.

    firejail --quiet --noprofile --read-only=/ --read-only=/home --read-only=/var \
             --read-only=/run/user --net=none --private-tmp --private-dev \
      python3 -I scripts/check_pretty.py [AUDIT_DIR]

For every command in the audit logs: wrap the original and the formatted text each in
a function body and ask bash for `declare -f`, its own canonical form (comments and
layout gone, structure kept). The two must be identical. A function body is only
*defined*, never run; the sandbox is there in case a logged command closes the brace
and escapes. Prints mismatches and a summary; exit 1 on any mismatch.
"""
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bash_pretty import pretty  # noqa: E402

audit = Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / ".claude" / "audit")


def unescape(s):
    return re.sub(r"\\(n|t|r|x[0-9a-f]{2})",
                  lambda m: {"n": "\n", "t": "\t", "r": "\r"}.get(m.group(1)) or chr(int(m.group(1)[1:], 16)), s)


def canon(body):
    r = subprocess.run(["bash", "--noprofile", "--norc", "-c", f"f() {{\n{body}\n}}\ndeclare -f f"],
                       capture_output=True, text=True, timeout=5, errors="replace")
    return r.stdout if r.returncode == 0 and r.stdout.startswith("f ()") else None


cmds = set()
for f in audit.glob("*.log"):
    for line in f.read_text(errors="replace").splitlines():
        if line.startswith("$ "):
            c = unescape(line[2:])
            if "\x00" not in c:
                cmds.add(c)

from concurrent.futures import ThreadPoolExecutor
import os


def judge(c):
    p = pretty(c)
    if p == c.strip():
        return "same", c, p
    a = canon(c)
    if a is None:
        return "skipped", c, p  # the original itself does not parse as a function body
    return ("changed" if a == canon(p) else "bad"), c, p


counts = {"same": 0, "changed": 0, "skipped": 0, "bad": 0}
with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
    for kind, c, p in pool.map(judge, sorted(cmds), chunksize=64):
        counts[kind] += 1
        if kind == "bad":
            print("MISMATCH\n--- original\n" + c + "\n--- pretty\n" + p + "\n")
same, changed, skipped, bad = counts["same"], counts["changed"], counts["skipped"], counts["bad"]
print(f"{len(cmds)} commands: {changed} reformatted and equivalent, {same} unchanged, "
      f"{skipped} original unparseable, {bad} MISMATCHES")
sys.exit(1 if bad else 0)
