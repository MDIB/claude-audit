"""Tests for scripts/bash_pretty.py.

    python3 -I tests/test_pretty.py        (or: pytest tests/)

Each case checks the layout we expect AND that bash reads the formatted text exactly as
it reads the original: both are wrapped in a function body and compared through
`declare -f`, bash's canonical form. Defining a function runs nothing, and every input
here is a fixed, harmless string.
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from bash_pretty import pretty  # noqa: E402


def canon(body: str) -> str:
    r = subprocess.run(["bash", "--noprofile", "--norc", "-c", f"f() {{\n{body}\n}}\ndeclare -f f"],
                       capture_output=True, text=True, timeout=5)
    assert r.returncode == 0, r.stderr
    return r.stdout


CASES = [
    # (input, expected layout)
    ("cd /srv/app; git status --short | head",
     "cd /srv/app\ngit status --short | head"),
    ("curl -s https://example.invalid/jobs/1 | sed -e 's/<[^>]*>/ /g' | tr -s ' ' | grep -oE '[0-9]+ items' | tail -8",
     "curl -s https://example.invalid/jobs/1 |\n  sed -e 's/<[^>]*>/ /g' |\n  tr -s ' ' |\n  grep -oE '[0-9]+ items' |\n  tail -8"),
    ("for f in a b c; do echo $f; done",
     "for f in a b c; do\n  echo $f\ndone"),
    ("if [[ -f x && -r x ]]; then cat x; else echo no; fi",
     "if [[ -f x && -r x ]]; then\n  cat x\nelse\n  echo no\nfi"),
    ("sleep 3 & echo $(date +%s) >&2",
     "sleep 3 &\necho $(date +%s) >&2"),
    # `|` inside ${…} is a pattern, not a pipe
    ("for p in 'a|b'; do x=${p%%|*}; y=${p##*|}; echo $x $y; done",
     "for p in 'a|b'; do\n  x=${p%%|*}\n  y=${p##*|}\n  echo $x $y\ndone"),
    # separators inside quotes, $( ), { } and [[ ]] are left alone
    ("echo 'a; b && c' \"$(ls | wc -l)\"; { echo x; echo y; } > out",
     "echo 'a; b && c' \"$(ls | wc -l)\"\n{ echo x; echo y; } > out"),
    # 2>&1 and &> are redirections, not background jobs
    ("make 2>&1 | tail -3; cmd &> log",
     "make 2>&1 | tail -3\ncmd &> log"),
    # a backslash-newline is deleted by bash, even mid-word
    ("echo 'a'\\\n'b' && true",
     "echo 'a''b' && true"),
    # long argument lists wrap with \ continuations
    ("rsync -a --delete --exclude .git --exclude node_modules --exclude '*.log' /srv/source/directory/ /srv/destination/directory/",
     "rsync -a --delete --exclude .git --exclude node_modules \\\n"
     "    --exclude '*.log' /srv/source/directory/ /srv/destination/directory/"),
]

CASES += [
    # a newline after && only continues the chain
    ("a &&\n  b", "a && b"),
    # blank lines between statements are dropped
    ("a\n\nb", "a\nb"),
]

CASES += [
    # found by review: `>|` is the clobber redirect, not a pipe
    ("echo x >| f; echo y", "echo x >| f\necho y"),
    # found by review: `then` after a comment must not be appended into the comment
    ("if true # c\nthen echo x; fi", "if true # c\nthen\n  echo x\nfi"),
    ("for i in 1 2 # c\ndo echo $i; done", "for i in 1 2 # c\ndo\n  echo $i\ndone"),
    ("if true # c d e\nthen echo x; fi", "if true # c d e\nthen\n  echo x\nfi"),
    # found by review: a continuation inside an operator joins it, as bash does
    ("echo a &\\\n& echo b", "echo a && echo b"),
    ("echo a |\\\n| echo b", "echo a || echo b"),
    # continuations: removed in double quotes, kept in single quotes
    ('echo "a\\\nb" | cat', 'echo "ab" | cat'),
    ("echo 'a\\\nb' | cat", "echo 'a\\\nb' | cat"),
]

UNCHANGED = [
    "true; ; false",                           # bash rejects this; dropping `;` would hide it
    "; ls",
    "a && ; b",
    "a &&",
    "echo ${ echo x; }",                       # bash 5.3 command substitution, not a parameter                                    # incomplete: shown as is, never "completed"
    "cat > f <<'EOF'\na; b | c\nEOF",          # heredoc bodies are raw text
    "x=$(cat <<EOF\nhi\nEOF\n)",                # …even inside $( )
    "case $x in a) echo a;; esac",             # case is not laid out
    "echo 'unterminated",                      # can't parse: leave it be
    "ls",
]


def test_layout_and_equivalence():
    for src, want in CASES:
        got = pretty(src)
        assert got == want, f"\n--- input\n{src}\n--- want\n{want}\n--- got\n{got}"
        assert canon(src) == canon(got), f"meaning changed for:\n{src}"


def test_left_unchanged():
    for src in UNCHANGED:
        assert pretty(src) == src.strip(), src


if __name__ == "__main__":
    test_layout_and_equivalence()
    test_left_unchanged()
    print(f"ok: {len(CASES)} layouts equivalent, {len(UNCHANGED)} left unchanged")
