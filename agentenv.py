#!/usr/bin/env python3
"""AgentEnv Compare: a deliberately small, read-only environment diagnostic."""
import argparse
import hashlib
import json
import os
import platform
import re
import shutil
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
    args = p.parse_args(argv)
    try:
        if args.action == "capture":
            write_new(args.out, capture(args.role, args.tools, args.private_paths))
            print("Snapshot contains absolute paths. Keep it private." if args.private_paths
                  else "Snapshot created. Review before sharing.")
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
