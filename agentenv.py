#!/usr/bin/env python3
"""AgentEnv Compare: a deliberately small, read-only environment diagnostic."""
import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

VERSION = "0.1.0-beta.1"
SCHEMA = "agentenv-compare/v0.1"
TOOLS = ("git", "python", "python3", "node", "npm", "uv", "rg", "codex", "claude")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}\Z")
FINGERPRINT = re.compile(r"[a-f0-9]{64}\Z")
MAX_BYTES = 128 * 1024

def fingerprint(path):
    # Compare process-resolved path identities, not executable contents.
    canonical = os.path.normcase(os.path.realpath(os.path.abspath(path)))
    return hashlib.sha256(os.fsencode(canonical)).hexdigest()

def capture(role, tools=TOOLS, include_paths=False):
    if not 1 <= len(tools) <= 100 or len(set(tools)) != len(tools):
        raise ValueError("Choose 1 to 100 distinct executable names")
    records = {}
    for name in tools:
        if not NAME.fullmatch(name):
            raise ValueError("Invalid executable name")
        resolved = shutil.which(name)
        entry = {"found": bool(resolved)}
        if resolved:
            entry["path_id"] = fingerprint(resolved)
            if include_paths:
                entry["private_path"] = os.path.abspath(resolved)
        records[name] = entry
    return {"schema": SCHEMA, "role": role, "os": platform.system(),
            "tools": records}

def validate(data):
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError("Unrecognized snapshot schema")
    if data.get("role") not in ("human", "agent"):
        raise ValueError("Invalid role")
    if data.get("os") not in ("Windows", "Linux", "Darwin", "FreeBSD"):
        raise ValueError("Unsupported operating system")
    tools = data.get("tools")
    if not isinstance(tools, dict) or len(tools) > 100:
        raise ValueError("Invalid tool inventory")
    for name, item in tools.items():
        if not NAME.fullmatch(name) or not isinstance(item, dict) or type(item.get("found")) is not bool:
            raise ValueError("Invalid tool entry")
        if item["found"] and not (isinstance(item.get("path_id"), str) and FINGERPRINT.fullmatch(item["path_id"])):
            raise ValueError("Invalid path fingerprint")
    return data

def load(path):
    with open(path, "rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Snapshot exceeds limit")
    try:
        return validate(json.loads(raw, object_pairs_hook=unique_keys))
    except (json.JSONDecodeError, UnicodeError, RecursionError) as exc:
        raise ValueError("Invalid snapshot JSON") from exc


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate snapshot key")
    return obj

def compare(human, agent):
    validate(human)
    validate(agent)
    if human["role"] != "human" or agent["role"] != "agent":
        raise ValueError("Expected human snapshot first, agent second")
    rows = []
    for name in sorted(set(human["tools"]) | set(agent["tools"])):
        h, a = human["tools"].get(name), agent["tools"].get(name)
        if h is None or a is None:
            status = "not_compared"
        elif h["found"] and not a["found"]:
            status = "missing_in_agent"
        elif a["found"] and not h["found"]:
            status = "agent_only"
        elif not h["found"] and not a["found"]:
            status = "missing_in_both"
        elif h["path_id"] != a["path_id"]:
            status = "different_path"
        else:
            status = "same_path"
        rows.append({"tool": name, "status": status})
    return {"schema": SCHEMA, "human_os": human["os"], "agent_os": agent["os"],
            "results": rows}

ADVICE = {
    "missing_in_agent": "Compare the agent's PATH with your terminal's PATH. Check the shell and installation.",
    "agent_only": "Check whether the agent uses a bundled or isolated installation.",
    "different_path": "Compare the resolved installs and their versions locally.",
    "missing_in_both": "Neither process resolves this command.",
    "same_path": "Path identifiers match. Check versions and execution separately.",
    "not_compared": "Capture the same tool list in both processes."
}

def render(result):
    lines = [f"AgentEnv Compare {VERSION}", f"Human: {result['human_os']} | Agent: {result['agent_os']}", ""]
    if result["human_os"] != result["agent_os"]:
        lines.append("Different operating systems: path differences may be expected.\n")
    for row in result["results"]:
        lines.append(f"{row['tool']:12} {row['status']} - {ADVICE[row['status']]}")
    lines += ["", "The diagnostic did not launch any detected tools.",
              "Shell aliases, versions, permissions, sandbox execution and runtime behavior are not verified."]
    return "\n".join(lines)

def write_new(path, data):
    # Never overwrite an existing snapshot.
    payload = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode()
    if len(payload) > MAX_BYTES:
        raise ValueError("Snapshot too large. Select fewer tools or omit --private-paths.")
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
        f.write(payload)

WORKTREE_SCHEMA = "agentenv-worktree-check/v1"
OBJECT_ID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")

def check_worktree(expected_root, expected_branch=None, expected_detached=False, expected_head=None):
    """Compare explicit intended Git identity with the checkout containing this process."""
    root = Path(expected_root)
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("Expected root must be an existing absolute directory.")
    if expected_detached == (expected_branch is not None):
        raise ValueError("Specify exactly one expected branch or detached HEAD.")
    if expected_branch is not None and (not expected_branch or
            expected_branch.startswith("refs/heads/") or
            any(ord(c) < 32 for c in expected_branch)):
        raise ValueError("Expected branch must be a short branch name.")
    if expected_head is not None and not OBJECT_ID.fullmatch(expected_head):
        raise ValueError("Expected HEAD must be a full lowercase Git object ID.")
    if expected_detached and expected_head is None:
        raise ValueError("A detached checkout requires an expected HEAD.")

    # Fail closed rather than silently ignoring Git routing/config overrides.
    if any(key.upper().startswith("GIT_") and key.upper() != "GIT_PAGER"
           for key in os.environ):
        raise ValueError("GIT_* environment settings are present; use a normal trusted Git shell.")
    git = shutil.which("git")
    if not git:
        raise ValueError("Git is not available on PATH.")
    git = os.path.abspath(git)
    cwd = Path.cwd().resolve(strict=True)
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1",
               GIT_TERMINAL_PROMPT="0")

    def probe(*args, detached_ok=False):
        try:
            result = subprocess.run([git, "--no-pager", *args], cwd=cwd, env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=5, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Git identity probe timed out.") from exc
        if detached_ok and result.returncode == 1 and not result.stdout:
            return None
        if result.returncode != 0 or not result.stdout.endswith(b"\n"):
            raise ValueError("Git identity unavailable; use a trusted, initialized working tree.")
        value = os.fsdecode(result.stdout[:-1])
        return value.removesuffix("\r") if os.name == "nt" else value

    actual_root = Path(probe("rev-parse", "--show-toplevel"))
    if not actual_root.is_absolute() or not actual_root.is_dir():
        raise ValueError("Git reported an invalid working-tree root.")
    actual_root = actual_root.resolve(strict=True)
    if actual_root not in (cwd, *cwd.parents):
        raise ValueError("Git's working tree does not contain the process directory.")
    branch = probe("symbolic-ref", "--quiet", "HEAD", detached_ok=True)
    head = probe("rev-parse", "--verify", "HEAD")
    if not OBJECT_ID.fullmatch(head):
        raise ValueError("Git reported an invalid HEAD.")
    # Detect obvious changes while the read-only probes were running.
    if (not os.path.samefile(actual_root, Path(probe("rev-parse", "--show-toplevel"))) or
            branch != probe("symbolic-ref", "--quiet", "HEAD", detached_ok=True) or
            head != probe("rev-parse", "--verify", "HEAD")):
        raise ValueError("Git identity changed during the check; try again.")
    checks = {
        "root": "match" if os.path.samefile(root, actual_root) else "mismatch",
        "branch": "match" if branch == (None if expected_detached else
                                           "refs/heads/" + expected_branch) else "mismatch",
        "head": "not_requested" if expected_head is None else
                ("match" if head == expected_head else "mismatch"),
    }
    return {"schema": WORKTREE_SCHEMA, "checks": checks,
            "verdict": "mismatch" if "mismatch" in checks.values() else "match"}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", action="version", version=f"AgentEnv Compare {VERSION}")
    sub = p.add_subparsers(dest="action", required=True)
    c = sub.add_parser("capture", help="Capture process executable resolution, does not launch executables.")
    c.add_argument("--role", required=True, choices=("human", "agent"))
    c.add_argument("--out", required=True, type=Path)
    c.add_argument("--tools", nargs="+", default=TOOLS, help="Names to check (default: %(default)s)")
    c.add_argument("--private-paths", action="store_true", help="Include absolute paths for local troubleshooting only.")
    d = sub.add_parser("compare", help="Compare two saved snapshots without executing anything.")
    d.add_argument("human", type=Path)
    d.add_argument("agent", type=Path)
    d.add_argument("--json", action="store_true")
    d.add_argument("--check", action="store_true",
                   help="Exit 1 unless every requested tool resolves to the same path.")
    w = sub.add_parser("worktree-check", help="Opt in to read-only Git identity probes in the current directory.")
    w.add_argument("--expect-root", required=True, type=Path, help="Intended absolute worktree root.")
    branch = w.add_mutually_exclusive_group(required=True)
    branch.add_argument("--expect-branch", help="Intended short branch name.")
    branch.add_argument("--expect-detached", action="store_true", help="Expect detached HEAD; requires --expect-head.")
    w.add_argument("--expect-head", help="Optional exact full Git object ID.")
    w.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    try:
        if args.action == "capture":
            write_new(args.out, capture(args.role, args.tools, args.private_paths))
            print("Snapshot contains absolute paths. Keep it private." if args.private_paths
                  else "Snapshot created. Review before sharing.")
        elif args.action == "worktree-check":
            result = check_worktree(args.expect_root, args.expect_branch,
                                    args.expect_detached, args.expect_head)
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                print("Worktree check:", result["verdict"])
                for name, status in result["checks"].items():
                    print(f"  {name}: {status}")
                print("Point-in-time identity only; no write protection or test verification.")
            return 1 if result["verdict"] == "mismatch" else 0
        else:
            result = compare(load(args.human), load(args.agent))
            print(json.dumps(result, indent=2) if args.json else render(result))
            if args.check and (not result["results"] or any(
                    row["status"] != "same_path" for row in result["results"])):
                return 1
    except FileExistsError:
        print("AgentEnv error: choose a new output file. Existing file preserved.", file=sys.stderr)
        return 2
    except OSError:
        print("AgentEnv error: check file location and permissions.", file=sys.stderr)
        return 2
    except (ValueError, TypeError) as e:
        print(f"AgentEnv error: {e}", file=sys.stderr)
        return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
