"""Real Git fixtures exercise the opt-in CLI without touching any existing repository."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("agentenv.py")


@unittest.skipUnless(shutil.which("git"), "Git is unavailable")
class WorktreeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.primary = self.root / "primary checkout"
        self.primary.mkdir()
        self.sibling = self.root / "sibling checkout"
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "-b", "main")
        (self.primary / "sample.txt").write_text("original\n", encoding="utf-8")
        self.git("add", "sample.txt")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-m", "fixture")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.git("worktree", "add", "-b", "agent/task", str(self.sibling))
        self.env = {k: v for k, v in self.env.items() if not k.upper().startswith("GIT_")}

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.primary,
                              env=self.env, check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True).stdout

    def cli(self, cwd, root=None, branch="agent/task", head=None, detached=False, env=None):
        args = [sys.executable, str(SCRIPT), "worktree-check",
                "--expect-root", str(root or self.sibling), "--json"]
        args += ["--expect-detached"] if detached else ["--expect-branch", branch]
        if head is not None:
            args += ["--expect-head", head]
        return subprocess.run(args, cwd=cwd, env=env or self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def verdict(self, result, code, root, branch, head):
        self.assertEqual(result.returncode, code, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["checks"], {"root": root, "branch": branch, "head": head})
        self.assertEqual(payload["verdict"], "match" if code == 0 else "mismatch")
        self.assertNotIn(str(self.root), result.stdout)
        self.assertNotIn("agent/task", result.stdout)
        self.assertNotIn(self.head, result.stdout)

    def test_correct_checkout_and_nested_directory(self):
        self.verdict(self.cli(self.sibling, head=self.head), 0, "match", "match", "match")
        nested = self.sibling / "subdir"
        nested.mkdir()
        self.verdict(self.cli(nested), 0, "match", "match", "not_requested")

    def test_sibling_at_same_commit_is_not_correct_checkout(self):
        self.verdict(self.cli(self.primary, head=self.head), 1, "mismatch", "mismatch", "match")

    def test_wrong_root_even_when_branch_matches(self):
        self.verdict(self.cli(self.primary, branch="main", head=self.head),
                     1, "mismatch", "match", "match")

    def test_wrong_branch_and_head(self):
        self.verdict(self.cli(self.sibling, branch="main", head="0" * len(self.head)),
                     1, "match", "mismatch", "mismatch")

    def test_detached_requires_exact_head(self):
        self.git("checkout", "--detach", cwd=self.sibling)
        self.verdict(self.cli(self.sibling, detached=True, head=self.head),
                     0, "match", "match", "match")
        self.verdict(self.cli(self.sibling, detached=True, head="0" * len(self.head)),
                     1, "match", "match", "mismatch")
        self.assertEqual(self.cli(self.sibling, detached=True).returncode, 2)

    def test_missing_git_context_relative_root_and_invalid_head(self):
        self.assertEqual(self.cli(self.root).returncode, 2)
        self.assertEqual(self.cli(self.sibling, root=Path(".")).returncode, 2)
        self.assertEqual(self.cli(self.sibling, head="abcd").returncode, 2)

    def test_refuses_git_environment_redirect(self):
        env = dict(self.env, GIT_DIR=str(self.primary / ".git"))
        result = self.cli(self.sibling, env=env)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(str(self.primary), result.stderr)

    def test_does_not_touch_user_changes_or_index(self):
        user_file = self.sibling / "sample.txt"
        user_file.write_text("local edit\n", encoding="utf-8")
        before = self.git("status", "--porcelain", cwd=self.sibling)
        self.verdict(self.cli(self.sibling, head=self.head), 0, "match", "match", "match")
        self.assertEqual(user_file.read_text(encoding="utf-8"), "local edit\n")
        self.assertEqual(self.git("status", "--porcelain", cwd=self.sibling), before)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.sibling).strip(), self.head)


if __name__ == "__main__":
    unittest.main()
