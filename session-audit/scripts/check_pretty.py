#!/usr/bin/env python3
"""check_pretty.py — prove bash_pretty changes layout only, never meaning.

    firejail --quiet --noprofile --read-only=/ --read-only=/home --read-only=/var \
             --blacklist=/run/user --net=none --private-tmp --private-dev \
             --caps.drop=all --seccomp --nonewprivs \
      python3 -I scripts/check_pretty.py [AUDIT_DIR]

It refuses to run outside firejail. Defining a function runs nothing, but a logged command
can close the function's brace and escape, and then it does run. The sandbox above makes
the filesystem read-only, cuts the network, and hides /run/user, where the ssh-agent,
gpg-agent and D-Bus sockets live (a read-only mount does not stop connect()).

For every command in the audit logs: wrap the original and the formatted text each in
a function body and ask bash for `declare -f`, its own canonical form (comments and
layout gone, structure kept). The two must be identical. A function body is only
*defined*, never run; the sandbox is there in case a logged command closes the brace
and escapes. Prints mismatches and a summary; exit 1 on any mismatch.
"""
import os
import re
import secrets
import signal
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bash_pretty import pretty  # noqa: E402

if os.environ.get("container") != "firejail" and "--no-sandbox" not in sys.argv:
    sys.exit("check_pretty: run this inside firejail (see the top of this file), or pass "
             "--no-sandbox if you have sandboxed it some other way")
sys.argv = [a for a in sys.argv if a != "--no-sandbox"]

audit = Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / ".claude" / "audit")


def unescape(s):
    return re.sub(r"\\(n|t|r|x[0-9a-f]{2})",
                  lambda m: {"n": "\n", "t": "\t", "r": "\r"}.get(m.group(1)) or chr(int(m.group(1)[1:], 16)), s)


def bash(script):
    """bash -c in its own process group, so a timeout kills whatever it started too."""
    p = subprocess.Popen(["bash", "--noprofile", "--norc", "-c", script], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True,
                         errors="replace", start_new_session=True)
    try:
        out, _ = p.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        return 1, ""
    return p.returncode, out


def canon(body):
    # A fresh random name per call: a logged command that closes the brace and escapes
    # cannot know it, so it cannot print a forged `declare -f` for the function we read.
    name = "f_" + secrets.token_hex(8)
    rc, out = bash(f"{name}() {{\n{body}\n}}\ndeclare -f {name}")
    if rc != 0 or not out.startswith(f"{name} ()"):
        return None
    return out[len(name):]


cmds = set()
for f in audit.glob("*.log"):
    for line in f.read_text(errors="replace").splitlines():
        if line.startswith("$ "):
            c = unescape(line[2:])
            if "\x00" not in c:
                cmds.add(c)

from concurrent.futures import ThreadPoolExecutor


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
print(f"{len(cmds)} commands: {changed} reformatted and proven equivalent, {same} left unchanged "
      f"(nothing to prove), {skipped} not compared (the original is not a valid function body), "
      f"{bad} MISMATCHES")
sys.exit(1 if bad else 0)
