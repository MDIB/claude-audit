"""bash_pretty — lay a one-line shell command out for reading, without changing it.

    pretty(cmd, width=72) -> str

Splits at the separators bash itself splits at (`;`, `&&`, `||`, `|`, `|&`, `&`, newline)
only where they stand outside quotes, `$(…)`, `(…)`, `{ …; }` and `[[ … ]]`; indents
`if`/`for`/`while`/`until` bodies; wraps an over-long simple command with `\\` line
continuations between words. A chain that fits on one line stays on one line.

Every break it adds is one bash reads identically: a newline in place of `;`, a newline
after a trailing `&&` `||` `|` `|&` or `&`, or a `\\`-newline between words. Anything it
can't be sure of (heredocs, `case`, unbalanced quotes) comes back unchanged.
scripts/check_pretty.py verifies equivalence with bash's own `declare -f` form.
"""
from __future__ import annotations

import re

INDENT = "  "
CHAIN_OPS = ("&&", "||", "|&", "|")
OPENERS = {"then", "do"}
CLOSERS = {"fi", "done"}


class Bail(Exception):
    """The command uses something this formatter does not lay out safely."""


# ── scanning ────────────────────────────────────────────────────────────────

def _skip_sq(s: str, i: int) -> int:
    j = s.find("'", i + 1)
    if j < 0:
        raise Bail("open single quote")
    return j + 1


def _skip_ansi(s: str, i: int) -> int:  # at the $ of $'…'
    i += 2
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == "'":
            return i + 1
        i += 1
    raise Bail("open $'")


def _skip_dq(s: str, i: int) -> int:
    i += 1
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == '"':
            return i + 1
        if s.startswith("$(", i):
            i = _skip_paren(s, i + 1)
            continue
        if s.startswith("${", i):
            i = _skip_brace(s, i)
            continue
        if c == "`":
            i = _skip_bt(s, i)
            continue
        i += 1
    raise Bail("open double quote")


def _skip_bt(s: str, i: int) -> int:
    i += 1
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == "`":
            return i + 1
        i += 1
    raise Bail("open backtick")


def _skip_paren(s: str, i: int) -> int:  # at '('
    depth = 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            i = _skip_sq(s, i)
            continue
        if s.startswith("$'", i):
            i = _skip_ansi(s, i)
            continue
        if c == '"':
            i = _skip_dq(s, i)
            continue
        if c == "`":
            i = _skip_bt(s, i)
            continue
        if s.startswith("${", i):
            i = _skip_brace(s, i)
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise Bail("open paren")


def _skip_brace(s: str, i: int) -> int:  # at the $ of ${…}
    depth = 0
    i += 1
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            i = _skip_sq(s, i)
            continue
        if c == '"':
            i = _skip_dq(s, i)
            continue
        if s.startswith("$(", i):
            i = _skip_paren(s, i + 1)
            continue
        if c == "`":
            i = _skip_bt(s, i)
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise Bail("open ${")


def _word_start(s: str, i: int) -> bool:
    return i == 0 or s[i - 1] in " \t\n;&|()"


def _word_end(s: str, i: int) -> bool:
    return i >= len(s) or s[i] in " \t\n;&|()<>"


def split_top(s: str) -> list[tuple[str, str]]:
    """[(statement, separator)] at top level; separator '' for the last one."""
    out: list[tuple[str, str]] = []
    buf: list[str] = []
    braces = 0
    dbracket = False
    i, n = 0, len(s)

    def flush(sep: str) -> None:
        out.append(("".join(buf), sep))
        buf.clear()

    while i < n:
        c = s[i]
        if c == "\\":
            if s.startswith("\\\n", i):  # a line continuation: bash deletes it outright
                pass
            else:
                buf.append(s[i:i + 2])
            i += 2
            continue
        if c == "'":
            j = _skip_sq(s, i)
        elif s.startswith("$'", i):
            j = _skip_ansi(s, i)
        elif c == '"':
            j = _skip_dq(s, i)
        elif c == "`":
            j = _skip_bt(s, i)
        elif s.startswith("${", i):
            j = _skip_brace(s, i)
        elif c == "(" or s.startswith("$(", i) or s.startswith("<(", i) or s.startswith(">(", i):
            j = _skip_paren(s, i if c == "(" else i + 1)
        elif c == "#" and _word_start(s, i):
            j = s.find("\n", i)
            j = n if j < 0 else j
        else:
            j = -1
        if j >= 0:
            buf.append(s[i:j])
            i = j
            continue

        if _word_start(s, i):
            word = re.match(r"[^\s;&|()<>]*", s[i:]).group(0)
            if word in ("case", "select", "coproc", "function"):
                raise Bail(word)
            if word == "{" and _word_end(s, i + 1):
                braces += 1
            elif word == "}" and _word_end(s, i + 1) and braces:
                braces -= 1
            elif word == "[[":
                dbracket = True
            elif word == "]]":
                dbracket = False
        if s.startswith("<<", i) and not s.startswith("<<<", i):
            raise Bail("heredoc")

        top = braces == 0 and not dbracket
        if top:
            if s.startswith(";;", i):
                raise Bail(";;")
            for op in ("&&", "||", "|&"):
                if s.startswith(op, i):
                    flush(op)
                    i += 2
                    break
            else:
                if c == "|" and i and s[i - 1] == ">":
                    buf.append(c)  # `>|` (clobber) is a redirection
                    i += 1
                    continue
                if c == "|":
                    flush("|")
                    i += 1
                    continue
                if c in ";\n":
                    flush(c)
                    i += 1
                    continue
                if c == "&" and s[i + 1:i + 2] != ">" and (i == 0 or s[i - 1] not in "<>"):
                    flush("&")
                    i += 1
                    continue
                buf.append(c)
                i += 1
            continue
        buf.append(c)
        i += 1
    if braces or dbracket:
        raise Bail("unbalanced group")
    flush("")
    # `a; ; b`, `; b`, `a && ; b`: bash rejects these, and dropping the empty statement
    # would show a command that parses. Blank lines (empty before a newline) are fine.
    for text, sep in out:
        if not text.strip() and sep in (";", "&") + CHAIN_OPS:
            raise Bail("empty statement")
    return out


def words(s: str) -> list[str]:
    """Split a simple command into its words, quotes and substitutions kept whole."""
    out: list[str] = []
    cur: list[str] = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c in " \t":
            if cur:
                out.append("".join(cur))
                cur = []
            i += 1
            continue
        if c == "\\":
            cur.append(s[i:i + 2])
            i += 2
            continue
        if c == "'":
            j = _skip_sq(s, i)
        elif s.startswith("$'", i):
            j = _skip_ansi(s, i)
        elif c == '"':
            j = _skip_dq(s, i)
        elif c == "`":
            j = _skip_bt(s, i)
        elif s.startswith("${", i):
            j = _skip_brace(s, i)
        elif c == "(" or s.startswith("$(", i) or s.startswith("<(", i) or s.startswith(">(", i):
            j = _skip_paren(s, i if c == "(" else i + 1)
        elif c == "#" and not cur:
            return out + [s[i:]]  # a comment: never wrap inside it
        else:
            j = i + 1
        cur.append(s[i:j])
        i = j
    if cur:
        out.append("".join(cur))
    return out


def join_continuations(s: str) -> str:
    """Delete every backslash-newline bash deletes: everywhere except inside single quotes,
    $'…' and comments. Done first, so `&\\⏎&` is seen as the `&&` bash sees."""
    if "\\\n" not in s:
        return s
    out: list[str] = []
    stack = ["n"]  # n: normal, d: "…", p: $( ) or ( ), e: ${ }
    i, n = 0, len(s)
    while i < n:
        top, c = stack[-1], s[i]
        if c == "\\":
            if s.startswith("\\\n", i):
                i += 2  # bash removes it
                continue
            out.append(s[i:i + 2])
            i += 2
            continue
        if top == "d":
            if c == '"':
                stack.pop()
            elif s.startswith("$(", i):
                stack.append("p")
                out.append("$(")
                i += 2
                continue
            elif s.startswith("${", i):
                stack.append("e")
                out.append("${")
                i += 2
                continue
            elif c == "`":
                raise Bail("backtick with continuation")
            out.append(c)
            i += 1
            continue
        # normal, paren or ${ } context
        if c == "'":
            j = _skip_sq(s, i)
            out.append(s[i:j])
            i = j
            continue
        if s.startswith("$'", i):
            j = _skip_ansi(s, i)
            if "\\\n" in s[i:j]:
                raise Bail("continuation inside $'")
            out.append(s[i:j])
            i = j
            continue
        if c == "#" and top != "e" and _word_start(s, i):
            j = s.find("\n", i)
            j = n if j < 0 else j
            out.append(s[i:j])  # a comment keeps its backslashes
            i = j
            continue
        if c == "`":
            raise Bail("backtick with continuation")
        if c == '"':
            stack.append("d")
        elif s.startswith("$(", i) or s.startswith("<(", i) or s.startswith(">(", i):
            stack.append("p")
            out.append(s[i:i + 2])
            i += 2
            continue
        elif c == "(":
            stack.append("p")
        elif c == ")" and top == "p":
            stack.pop()
        elif s.startswith("${", i):
            stack.append("e")
            out.append("${")
            i += 2
            continue
        elif c == "}" and top == "e":
            stack.pop()
        out.append(c)
        i += 1
    if stack != ["n"]:
        raise Bail("unbalanced while joining continuations")
    return "".join(out)


# ── layout ──────────────────────────────────────────────────────────────────

def _wrap(stmt: str, indent: str, width: int, tail: str) -> list[str]:
    """One simple command, wrapped with ` \\` between words if it is too long."""
    line = indent + stmt + tail
    if len(line) <= width or "\n" in stmt:
        return [line]
    ws = words(stmt)
    if len(ws) < 3:
        return [line]
    cont = indent + INDENT * 2
    lines: list[str] = []
    line_words = [ws[0]]
    pre = indent
    for w in ws[1:]:
        if len(pre + " ".join(line_words + [w])) <= width:
            line_words.append(w)
            continue
        # Break here, but keep a flag together with its value (`--exclude '*.log'`).
        carry = []
        if len(line_words) > 1 and line_words[-1].startswith("-") and "=" not in line_words[-1] \
                and not w.startswith("-"):
            carry = [line_words.pop()]
        lines.append(pre + " ".join(line_words) + " \\")
        pre = cont
        line_words = carry + [w]
    cur = pre + " ".join(line_words)
    lines.append(cur + tail)
    return lines


def _chains(parts: list[tuple[str, str]]) -> list[tuple[list[tuple[str, str]], str]]:
    """Group statements joined by && || | |& into chains; each ends with ; \\n & or ''."""
    chains = []
    cur: list[tuple[str, str]] = []
    for text, sep in parts:
        if not text.strip() and sep == "\n" and cur:
            continue  # `a &&⏎ b`: the newline only continues the chain
        cur.append((text.strip(), sep))
        if sep not in CHAIN_OPS:
            chains.append((cur, sep))
            cur = []
    if cur:
        chains.append((cur, ""))
    return chains


def pretty(cmd: str, width: int = 72) -> str:
    src = cmd.strip()
    if not src or re.search(r"<<(?!<)", src):
        return src  # heredoc bodies are raw text: never re-lay them out
    if re.search(r"\$\{[\s|]", src):
        return src  # bash 5.3 `${ cmd; }` / `${| cmd; }`: a command substitution, not a parameter
    try:
        src = join_continuations(src)
        parts = split_top(src)
        chains = _chains(parts)
        return "\n".join(_layout(chains, width)).rstrip()
    except (Bail, AttributeError, IndexError):
        return src


def _layout(chains, width: int) -> list[str]:
    lines: list[str] = []
    depth = 0
    for chain, end in chains:
        if not chain or (len(chain) == 1 and not chain[0][0]):
            if end == "&" and lines:
                lines[-1] += " &"
            continue
        head = chain[0][0]
        first = head.split(None, 1)[0] if head else ""

        if first in CLOSERS:
            depth = max(0, depth - 1)
        if first in OPENERS:
            # `then` / `do` go on the line of the condition: `if x; then`
            rest = head[len(first):].strip()
            prev = words(lines[-1].strip()) if lines else []
            if prev and not prev[-1].startswith("#"):
                lines[-1] += "; " + first
            else:
                # The line ends in a comment: `; then` would land inside it.
                lines.append(INDENT * depth + first)
            depth += 1
            if not rest:
                if len(chain) == 1:
                    continue
                chain = chain[1:]
            else:
                chain = [(rest, chain[0][1])] + chain[1:]
            head = chain[0][0]
            first = head.split(None, 1)[0]
        if first in ("else", "elif"):
            depth = max(0, depth - 1)
            rest = head[len(first):].strip()
            if first == "else":
                lines.append(INDENT * depth + "else")
                depth += 1
                if not rest:
                    continue
                chain = [(rest, chain[0][1])] + chain[1:]
        ind = INDENT * depth
        tail = " &" if end == "&" else ""

        joined = "".join(t + (f" {op} " if op in CHAIN_OPS else "") for t, op in chain).rstrip()
        if len(ind) + len(joined) + len(tail) <= width or len(chain) == 1:
            if len(chain) == 1:
                lines += _wrap(chain[0][0], ind, width, tail)
            else:
                lines.append(ind + joined + tail)
        else:
            for k, (t, op) in enumerate(chain):
                pre = ind if k == 0 else ind + INDENT
                last = k == len(chain) - 1
                lines += _wrap(t, pre, width, tail if last else f" {op}")
    return lines
