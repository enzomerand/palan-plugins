"""Tests for hooks/git-guard.sh: exit code 2 means the command is refused."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

GUARD = Path(__file__).resolve().parents[1] / "hooks/git-guard.sh"


class GitGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        cls.main, cls.feature = cls.base / "on main", cls.base / "feature"
        for path, branch in ((cls.main, "main"), (cls.feature, "topic")):
            subprocess.run(["git", "init", "-q", "-b", branch, str(path)], check=True)
            subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.com",
                            "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "x"], check=True)

    def refused(self, command, cwd=None):
        done = subprocess.run(["bash", str(GUARD)], cwd=cwd or self.base, text=True, capture_output=True,
                              input=json.dumps({"tool_input": {"command": command}}))
        return done.returncode == 2

    def test_plain_commands_are_judged_by_the_current_folder(self):
        self.assertTrue(self.refused("git commit -m x", self.main))
        self.assertFalse(self.refused("git commit -m x", self.feature))
        self.assertTrue(self.refused("git push origin main", self.feature))
        self.assertTrue(self.refused("git push --force", self.feature))

    def test_dash_c_commands_are_judged_by_their_own_folder(self):
        self.assertTrue(self.refused(f"git -C '{self.main}' commit -m x"))
        self.assertTrue(self.refused(f'git -C "{self.main}" push'))
        self.assertFalse(self.refused(f"git -C {self.feature} commit -m x", self.main))

    def test_other_global_options_do_not_hide_the_command(self):
        for command in (f"git -C '{self.main}' -c user.name=x commit -m x",
                        f"git --no-pager -C '{self.main}' push",
                        f"git -C {self.feature} -C '../on main' commit -m x"):
            self.assertTrue(self.refused(command), command)
        self.assertTrue(self.refused("git -c user.name=x commit -m x", self.main))
        self.assertTrue(self.refused("git --no-pager push origin main", self.feature))
        self.assertFalse(self.refused(f"git -C {self.feature} -c user.name=x commit -m x", self.main))

    def test_dash_c_does_not_hide_forbidden_pushes_and_secrets(self):
        self.assertTrue(self.refused(f"git -C {self.feature} push origin main"))
        self.assertTrue(self.refused(f"git -C {self.feature} push --force"))
        self.assertTrue(self.refused(f"git -C {self.feature} add .env"))
        self.assertFalse(self.refused(f"git -C {self.feature} push -u origin topic"))


if __name__ == "__main__":
    unittest.main()
