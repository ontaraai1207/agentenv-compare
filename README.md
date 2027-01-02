# AgentEnv Compare

[![Tests](https://github.com/ontaraai1207/agentenv-compare/actions/workflows/test.yml/badge.svg)](https://github.com/ontaraai1207/agentenv-compare/actions/workflows/test.yml)

[Download the beta](https://github.com/ontaraai1207/agentenv-compare/releases/tag/v0.1.0-beta.1) · [Share what happened](https://github.com/ontaraai1207/agentenv-compare/issues/1) · [Contribute a test case](CONTRIBUTING.md)

Git works in your terminal. Your AI coding agent says it can't find Git. **Which tools can each process see, and do they resolve to the same place?**

AgentEnv Compare checks command lookup with one Python script. It works offline, uses only the standard library and never launches the tools it finds during capture or comparison. The separate, opt-in worktree check runs read-only Git identity commands.

| Tool | Example result | Where to look next |
| --- | --- | --- |
| git | `missing_in_agent` | Check which PATH the agent inherited when it started. |
| node | `different_path` | Check for a version manager or a second installation. |
| rg | `missing_in_both` | Check the command name and installation in both environments. |

[Run a three-command PATH experiment](https://ontaraai1207.github.io/context-weigh/same-command.html) with temporary files, or [read the sample output](DEMO.txt).

## Try it with one command

From the extracted repository, run this with Python 3.12+.

```sh
python -m unittest -v test_agentenv.CompareTests.test_cli_process_mismatch
```

The test creates temporary directories, simulates two different search paths and checks the CLI's JSON output. An `OK` means it detected a missing Git command and a different Node path in the example. Your installed tools stay untouched. [See the example report](DEMO.txt).

## Compare two environments

Download the [source archive](https://github.com/ontaraai1207/agentenv-compare/archive/refs/heads/main.zip) and extract it. Only `agentenv.py` is needed. Use Python 3.12+ in each environment. Substitute `python3` on macOS or Linux, or `py -3` on Windows, as needed.

**1. In your regular terminal**, run this from the extracted directory.

```sh
python agentenv.py capture --role human --out human.snapshot.json --tools git node rg
```

**2. Ask your agent to run the next command in its own execution environment.** Running both captures in the same terminal measures that terminal twice.

```sh
python agentenv.py capture --role agent --out agent.snapshot.json --tools git node rg
```

**3. In your terminal**, put both files in the same directory and run the comparison.

```sh
python agentenv.py compare human.snapshot.json agent.snapshot.json
```

If the agent runs in a separate container, copy the script in and retrieve only its snapshot through a trusted channel. Keep the human snapshot local. An explicit interpreter path works if Python is missing from PATH. Without an available interpreter, capture cannot run.

## Interpret the result

The other three possible statuses are `agent_only` (only the agent finds the command), `not_compared` (the tool was omitted from one capture) and `same_path` (the canonical path identifiers match). When results surprise you, repeat both captures with the same tool list, Python version and working directory. Choose fresh filenames. Capture refuses to overwrite files.

Omit `--tools` on both sides to check git, python, python3, node, npm, uv, rg, codex and claude. You can supply up to 100 distinct command names. Use plain names without directories or arguments.

### Automation

```sh
python agentenv.py compare human.snapshot.json agent.snapshot.json --json --check
```

The JSON report contains the schema, both OS names and a sorted `results` list of tool/status pairs. Normal comparisons exit 0 even with differences. With `--check`, 0 requires a nonempty report with every tool at `same_path`. Other valid reports exit 1, including tools missing in both. Input and file errors exit 2. Use `--version` or a subcommand's `--help` for details.

## Check the intended Git worktree (experimental)

An agent may be operating in a sibling worktree or the original checkout even when both have the same commit. Before editing or committing, obtain the **intended** absolute worktree root, short branch name and (optionally) full HEAD object ID independently, for example from the human's task assignment. Run this from the agent's actual working directory, using an absolute path to the downloaded script:

```sh
python /path/to/agentenv.py worktree-check --expect-root "/path/to/intended-worktree" --expect-branch agent/task --expect-head FULL_COMMIT_ID --json
```

Replace all placeholders with your actual paths, branch and full lowercase object ID. Windows users can supply an absolute Windows path. Omit `--expect-head` if the expected commit is intentionally allowed to advance; use `--expect-detached --expect-head FULL_COMMIT_ID` instead of `--expect-branch` for a detached checkout. The expected root must be the worktree root, not a subdirectory.

The example below shows a check run in the wrong sibling worktree at the same commit.

```
Worktree check: mismatch
  root: mismatch
  branch: mismatch
  head: match
```

Exit 0 means all requested identities match, 1 means mismatch, and 2 means the identity could not be verified or an input was invalid. JSON reports only the status of each check, never the actual path, branch or commit. If the commit was not requested, its status is `not_requested`. No snapshot file is created.

Only this explicit subcommand launches Git. It requires a trusted Git installation on PATH and a trusted, initialized local repository. It calls read-only `rev-parse` and `symbolic-ref` commands, refuses GIT_* environment settings (other than GIT_PAGER, with paging disabled), uses timeouts, and does not modify the checkout, index or refs. It cannot attest to another process, prevent concurrent edits, guarantee future checks or prove that tests ran. It is a point-in-time diagnostic, not a sandbox or write guard. A matching result is not permission to modify unrelated files.

## Privacy and limits

- Snapshots include role, OS, tool names, presence and deterministic SHA-256 fingerprints of canonical paths. Someone can guess common paths or link repeated captures. Reports omit fingerprints and paths but still reveal tool names and OS. Review before sharing.
- Add `--private-paths` to capture only for local troubleshooting. It stores absolute paths, which may include usernames. Use a private folder. POSIX files are created with owner-only access. Windows permissions depend on the folder. Keep snapshots out of version control.
- Lookup uses Python's `shutil.which`. PATH, Windows PATHEXT, Python version and working directory can affect results. Network-mounted PATH entries can cause OS filesystem access. The script makes no network requests, installs nothing and changes no settings.
- Shell aliases and functions are outside this check. Symlinks may resolve to one target. Identical paths in two containers can hold different binaries. Different operating systems often have different layouts. Verify versions, permissions and runtime behavior separately.

## Development

Run `python -m unittest discover -v`. [GitHub Actions](https://github.com/ontaraai1207/agentenv-compare/actions) runs the suite on Linux, Windows and macOS with Python 3.12 and 3.14. Fixtures simulate separate processes without launching an AI agent. Worktree tests create disposable Git repositories and sibling worktrees; they do not modify an existing checkout.

[Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
