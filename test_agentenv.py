import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import agentenv as a

def entry(token=None):
    return {"found": False} if token is None else {"found": True, "path_id": token * 64}

def snap(role, tools, osname="Windows"):
    return {"schema": a.SCHEMA, "role": role, "os": osname, "tools": tools}

class CompareTests(unittest.TestCase):
    def test_six_states(self):
        human = snap("human", {"git": entry("a"), "node": entry("b"), "npm": entry(), "rg": entry(), "uv": entry("d")})
        agent = snap("agent", {"git": entry("a"), "node": entry("c"), "npm": entry("e"), "rg": entry(), "uv": entry(), "python": entry()})
        got = {x["tool"]: x["status"] for x in a.compare(human, agent)["results"]}
        self.assertEqual(got, {"git":"same_path", "node":"different_path", "npm":"agent_only", "rg":"missing_in_both", "uv":"missing_in_agent", "python":"not_compared"})

    def test_compare_resolves_symlinks_but_not_identical_copies(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Path(directory) / "original"
            duplicate = Path(directory) / "duplicate"
            link = Path(directory) / "alias"
            original.write_bytes(b"placeholder")
            duplicate.write_bytes(original.read_bytes())

            def capture(role, path):
                with patch.object(a.shutil, "which", return_value=str(path)):
                    return a.capture(role, ["git"])

            human = capture("human", original)
            with self.subTest(case="independent copy"):
                report = a.compare(human, capture("agent", duplicate))
                self.assertEqual(report["results"][0]["status"], "different_path")

            with self.subTest(case="symlink"):
                try:
                    link.symlink_to(original)
                except (OSError, NotImplementedError):
                    self.skipTest("File symlinks unavailable")
                report = a.compare(human, capture("agent", link))
                self.assertEqual(report["results"][0]["status"], "same_path")

    def test_different_os_warning(self):
        got = a.compare(snap("human", {}, "Windows"), snap("agent", {}, "Linux"))
        self.assertIn("may be expected", a.render(got))

    def test_invalid_roles(self):
        with self.assertRaises(ValueError):
            a.compare(snap("agent", {}), snap("human", {}))

    def test_invalid_fingerprint(self):
        with self.assertRaises(ValueError):
            a.validate(snap("human", {"git":{"found":True,"path_id":"bad"}}))

    def test_path_not_exported(self):
        with patch.object(a.shutil, "which", return_value="/fictional/private-directory/git"):
            data = a.capture("human", ["git"])
        text = json.dumps(data)
        self.assertNotIn("fictional", text)
        self.assertNotIn("private_path", text)

    def test_compare_does_not_echo_private_paths(self):
        h = snap("human", {"git": {**entry("a"), "private_path":"/fake/secret-folder/git"}})
        report = a.compare(h, snap("agent", {"git":entry("b")}))
        self.assertNotIn("secret-folder", json.dumps(report))

    def test_capture_refuses_paths_as_names(self):
        with self.assertRaises(ValueError):
            a.capture("human", ["../abc"])

    def test_exclusive_output(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"snap.json"
            a.write_new(p, {"x": 1})
            with self.assertRaises(FileExistsError):
                a.write_new(p, {"x": 2})
            self.assertEqual(json.loads(p.read_text()), {"x": 1})

    def test_cli_process_mismatch(self):
        # Fake executables are not launched, and contain unusable text.
        script = Path(a.__file__).resolve()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for role in ("human", "agent"):
                folder = root/role
                folder.mkdir()
                names = ["git","node"] if role=="human" else ["node"]
                for name in names:
                    path = folder/(name + ".exe" if os.name == "nt" else name)
                    path.write_text("NOT EXECUTABLE CODE")
                    if os.name != "nt":
                        path.chmod(0o755)
                env = dict(os.environ, PATH=str(folder))
                if os.name == "nt":
                    env["PATHEXT"] = ".EXE"
                subprocess.run([sys.executable, str(script), "capture", "--role", role, "--out", str(root/(role+".json")), "--tools","git","node"], env=env, check=True, capture_output=True)
            r = subprocess.run([sys.executable, str(script), "compare", str(root/"human.json"), str(root/"agent.json"), "--json"], check=True, capture_output=True, text=True)
            got = {x["tool"]:x["status"] for x in json.loads(r.stdout)["results"]}
            self.assertEqual(got, {"git":"missing_in_agent","node":"different_path"})
            self.assertNotIn(str(root), r.stdout)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def cli(self, *args):
        return subprocess.run([sys.executable, a.__file__, *args], text=True, capture_output=True)

    def test_check_status_and_json(self):
        h = self.root / "human.json"
        a.write_new(h, snap("human", {"git": entry("a")}))
        for name, item, code in [("same", entry("a"), 0), ("missing", entry(), 1),
                                 ("different", entry("b"), 1), ("omitted", None, 1)]:
            with self.subTest(name=name):
                other = self.root / name
                a.write_new(other, snap("agent", {"git": item} if item else {}))
                result = self.cli("compare", h, other, "--json", "--check")
                self.assertEqual(result.returncode, code)
                self.assertEqual(json.loads(result.stdout)["results"][0]["tool"], "git")
                self.assertNotIn("path_id", result.stdout)

    def test_duplicate_key(self):
        path = self.root / "duplicate"
        path.write_text('{"role":"agent","role":"human"}')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            a.load(path)

    def test_size_limit(self):
        path = self.root / "large"
        with self.assertRaises(ValueError):
            a.write_new(path, {"x": "x" * a.MAX_BYTES})
        self.assertFalse(path.exists())
        path.write_bytes(b"x" * (a.MAX_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "exceeds"):
            a.load(path)

    def test_malformed_input(self):
        path = self.root / "sensitive"
        for payload in [b"[", b"[" * 2000, b"\xff", b"null"]:
            path.write_bytes(payload)
            result = self.cli("compare", path, path)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("Traceback", result.stderr)
            self.assertNotIn("sensitive", result.stderr)

    def test_duplicate_tools(self):
        with self.assertRaises(ValueError):
            a.capture("human", ["git", "git"])

    def test_private_mode(self):
        path = self.root / "local"
        with patch.object(a.shutil, "which", return_value=sys.executable):
            a.write_new(path, a.capture("human", ["python"], True))
        self.assertEqual(a.load(path)["tools"]["python"]["private_path"], os.path.abspath(sys.executable))
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_no_launch(self):
        with patch.object(a.shutil, "which", return_value=sys.executable), \
                patch("subprocess.Popen", side_effect=AssertionError), \
                patch("os.system", side_effect=AssertionError):
            self.assertTrue(a.capture("agent", ["python"])["tools"]["python"]["found"])


if __name__ == "__main__":
    unittest.main()
