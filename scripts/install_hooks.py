#!/usr/bin/env python3
"""
install_hooks.py — installs the claude-audit hooks into ~/.claude/settings.json

Installs two independent pieces:

  AUDIT (logging):
    1. Copies scripts/audit-bash.sh -> ~/.claude/hooks/audit-bash.sh
       (substituting audit_dir from config.yaml)
    2. Merges a PreToolUse "Bash" hook into ~/.claude/settings.json

  GUARD (credential clearance — see README "Credential clearance guard"):
    3. Creates ~/.claude/guard/ (0700) with a fresh random key file (0600),
       copies guard-lib.sh + guard-ctl.sh there, initializes the encrypted
       registry, and copies credential-guard.sh -> ~/.claude/hooks/
    4. Merges a PreToolUse "Bash|Read|Grep|Glob" hook into settings.json,
       ordered BEFORE the audit hook

Everything is non-destructive and idempotent — safe to run multiple times.
Existing hooks, settings, keys, and registry contents are never overwritten
(script files ARE refreshed on each run so upgrades propagate).

Usage:
  python scripts/install_hooks.py [--dry-run] [--skip-guard] [--skip-audit]

Requirements: POSIX-ish environment with bash, jq, openssl (Linux, macOS,
WSL, or Git Bash on Windows). The installer itself is pure Python.
"""
from __future__ import annotations

import argparse
import json
import secrets
import shutil
import stat
import subprocess
import sys
from pathlib import Path

# ── locate repo root ──────────────────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).parent.resolve()
REPO_ROOT = SCRIPT_DIR.parent

# ── paths ─────────────────────────────────────────────────────────────────────
CLAUDE_DIR = Path.home() / ".claude"
HOOKS_DIR = CLAUDE_DIR / "hooks"
CLAUDE_SETTINGS = CLAUDE_DIR / "settings.json"

AUDIT_SRC = SCRIPT_DIR / "audit-bash.sh"
AUDIT_DST = HOOKS_DIR / "audit-bash.sh"
AUDIT_HOOK = {"matcher": "Bash", "command": f"bash {AUDIT_DST}"}

GUARD_SRC_DIR = SCRIPT_DIR / "guard"
GUARD_DIR = CLAUDE_DIR / "guard"
GUARD_HOOK_DST = HOOKS_DIR / "credential-guard.sh"
GUARD_HOOK = {
    "matcher": "Bash|Read|Grep|Glob",
    "command": f"bash {GUARD_HOOK_DST}",
    "timeout": 15,
    "statusMessage": "credential clearance check",
}


def _make_executable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


def load_config() -> dict:
    """Load config.yaml — same search order as claude_audit/config.py."""
    try:
        import yaml
    except ImportError:
        print("pyyaml not installed — run: pip install pyyaml", file=sys.stderr)
        sys.exit(1)

    search = [
        REPO_ROOT / "config.yaml",
        Path.home() / ".config" / "claude-audit" / "config.yaml",
    ]
    for path in search:
        if path.exists():
            with open(path) as f:
                data = yaml.safe_load(f) or {}
            print(f"  config : {path}")
            return data

    print("  config : not found — using defaults")
    return {}


# ── audit hook ────────────────────────────────────────────────────────────────

def install_audit_script(audit_dir: str, dry_run: bool) -> None:
    """Copy audit-bash.sh to ~/.claude/hooks/, substituting __AUDIT_DIR__."""
    dst_text = AUDIT_SRC.read_text().replace("__AUDIT_DIR__", audit_dir)
    if dry_run:
        print(f"  [dry-run] would write {AUDIT_DST}")
        return
    HOOKS_DIR.mkdir(parents=True, exist_ok=True)
    AUDIT_DST.write_text(dst_text)
    _make_executable(AUDIT_DST)
    print(f"  written : {AUDIT_DST}")


# ── guard files ───────────────────────────────────────────────────────────────

def install_guard_files(dry_run: bool) -> None:
    """Create ~/.claude/guard, key, registry; copy guard scripts."""
    if dry_run:
        print(f"  [dry-run] would set up {GUARD_DIR} and write {GUARD_HOOK_DST}")
        return

    GUARD_DIR.mkdir(parents=True, exist_ok=True)
    GUARD_DIR.chmod(0o700)
    (GUARD_DIR / "grants").mkdir(exist_ok=True)
    (GUARD_DIR / "grants").chmod(0o700)

    key_file = GUARD_DIR / ".guard.key"
    if not key_file.exists():
        key_file.write_text(secrets.token_urlsafe(32) + "\n")
        key_file.chmod(0o600)
        print(f"  created : {key_file} (new random key)")
    else:
        print(f"  kept    : {key_file} (existing key untouched)")

    for name in ("guard-lib.sh", "guard-ctl.sh"):
        shutil.copy2(GUARD_SRC_DIR / name, GUARD_DIR / name)
        _make_executable(GUARD_DIR / name)
        print(f"  written : {GUARD_DIR / name}")

    HOOKS_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(GUARD_SRC_DIR / "credential-guard.sh", GUARD_HOOK_DST)
    _make_executable(GUARD_HOOK_DST)
    print(f"  written : {GUARD_HOOK_DST}")

    # Initialize the encrypted registry (no-op if it already exists and verifies)
    result = subprocess.run(
        ["bash", str(GUARD_DIR / "guard-ctl.sh"), "init"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(f"  ERROR initializing registry:\n{result.stderr}", file=sys.stderr)
        sys.exit(1)
    print(f"  registry: {result.stdout.strip()}")


# ── settings.json merge ───────────────────────────────────────────────────────

def install_settings_hooks(hook_specs: list[dict], dry_run: bool) -> None:
    """
    Non-destructively merge PreToolUse hooks into ~/.claude/settings.json.
    hook_specs are inserted in order at the FRONT (guard before audit before
    everything else). Idempotent: an entry whose command already exists under
    the same matcher is skipped.
    """
    settings: dict = {}
    if CLAUDE_SETTINGS.exists():
        try:
            settings = json.loads(CLAUDE_SETTINGS.read_text())
        except json.JSONDecodeError as e:
            print(f"  ERROR: {CLAUDE_SETTINGS} is not valid JSON: {e}", file=sys.stderr)
            sys.exit(1)

    hooks: dict = settings.setdefault("hooks", {})
    pre_tool_use: list = hooks.setdefault("PreToolUse", [])
    changed = False

    for spec in reversed(hook_specs):  # reversed so the first spec ends up first
        matcher, command = spec["matcher"], spec["command"]
        entry = next((e for e in pre_tool_use if e.get("matcher") == matcher), None)
        if entry and any(h.get("command") == command for h in entry.get("hooks", [])):
            print(f"  skipped : [{matcher}] hook already present")
            continue
        if entry is None:
            entry = {"matcher": matcher, "hooks": []}
            pre_tool_use.insert(0, entry)
        hook_obj = {"type": "command", "command": command}
        for k in ("timeout", "statusMessage"):
            if k in spec:
                hook_obj[k] = spec[k]
        entry["hooks"].insert(0, hook_obj)
        changed = True
        print(f"  merged  : [{matcher}] {command}")

    if not changed:
        return
    if dry_run:
        print(f"  [dry-run] would update {CLAUDE_SETTINGS}")
        return
    CLAUDE_SETTINGS.write_text(json.dumps(settings, indent=2) + "\n")
    print(f"  updated : {CLAUDE_SETTINGS}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Install claude-audit hooks into Claude Code")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be done without making changes")
    parser.add_argument("--skip-guard", action="store_true", help="Do not install the credential clearance guard")
    parser.add_argument("--skip-audit", action="store_true", help="Do not install the audit logging hook")
    args = parser.parse_args()

    print("claude-audit hook installer")
    print("=" * 40)

    for tool in ("bash", "jq", "openssl"):
        if shutil.which(tool) is None:
            print(f"  WARNING: '{tool}' not found on PATH — the hooks need it at runtime", file=sys.stderr)

    hook_specs: list[dict] = []

    if not args.skip_audit:
        config = load_config()
        audit_dir = str(Path(config.get("audit_dir", str(CLAUDE_DIR / "audit"))).expanduser())
        print(f"  audit_dir: {audit_dir}")
        print()
        print("Installing audit hook script...")
        install_audit_script(audit_dir, args.dry_run)
        hook_specs.append(AUDIT_HOOK)

    if not args.skip_guard:
        print()
        print("Installing credential clearance guard...")
        install_guard_files(args.dry_run)
        hook_specs.insert(0, GUARD_HOOK)  # guard runs before audit

    print()
    print("Updating ~/.claude/settings.json...")
    install_settings_hooks(hook_specs, args.dry_run)

    print()
    if args.dry_run:
        print("Dry run complete. Re-run without --dry-run to apply.")
    else:
        print("Done.")
        print()
        print("Next step: open /hooks in Claude Code (or restart it) to reload the config.")


if __name__ == "__main__":
    main()
