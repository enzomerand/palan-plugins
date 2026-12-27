"""Tests for skills/update/scripts/plugins.py. Real git repositories, fake `claude` CLI."""
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPT = Path(__file__).resolve().parents[1] / "skills/update/scripts/plugins.py"
spec = importlib.util.spec_from_file_location("plugins", SCRIPT)
plugins = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugins)


def git(cwd, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    done = subprocess.run(["git", *identity, *args], cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content, indent=2) + "\n")


class FakeClaude:
    """Stands in for the CLI: `plugin update` installs whatever version the folder holds."""

    def __init__(self, root, installed):
        self.root, self.installed = root, installed
        self.broken_update, self.failing, self.calls = False, (), []

    def __call__(self, *args):
        self.calls.append(args)
        if args[:2] == ("plugin", "list"):
            return 0, json.dumps(self.installed)
        if args[:2] == ("plugin", "update") and not self.broken_update:
            for entry in self.installed:
                if entry["id"] == args[2]:
                    name = args[2].split("@")[0]
                    manifest = self.root / "plugins" / name / ".claude-plugin/plugin.json"
                    entry["version"] = json.loads(manifest.read_text())["version"]
        return (1, "boom") if set(args) & set(self.failing) else (0, "")


class PluginsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.config, self.live, self.work = base / "config", base / "live", base / "work"
        origin = base / "origin.git"
        git(base, "init", "-q", "--bare", "-b", "main", str(origin))
        git(base, "init", "-q", "-b", "main", str(self.live))
        write(self.live / ".claude-plugin/marketplace.json",
              {"name": "palan", "plugins": [{"name": "dev", "source": "./plugins/dev"}]})
        write(self.live / "plugins/dev/.claude-plugin/plugin.json", {"name": "dev", "version": "1.2.3"})
        write(self.live / "plugins/dev/skills/feature/SKILL.md", "v1\n")
        git(self.live, "add", "-A")
        git(self.live, "commit", "-qm", "init")
        git(self.live, "remote", "add", "origin", str(origin))
        git(self.live, "push", "-qu", "origin", "main")
        git(base, "clone", "-q", str(origin), str(self.work))
        self.register({"source": "directory", "path": str(self.live)})
        self.claude = FakeClaude(self.live, [self.entry("dev@palan", "1.2.3")])

    def register(self, source):
        write(self.config / "plugins/known_marketplaces.json",
              {"palan": {"source": source, "installLocation": str(self.live)}})

    @staticmethod
    def entry(plugin_id, version, enabled=True):
        return {"id": plugin_id, "version": version, "scope": "user", "enabled": enabled}

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = plugins.main(list(args), config=self.config, claude=self.claude)
        return code, out.getvalue()

    def release(self):
        write(self.work / "plugins/dev/skills/feature/SKILL.md", "v2\n")
        self.run_cli("bump", "dev", "minor", "--root", str(self.work))
        git(self.work, "commit", "-qam", "release")
        git(self.work, "push", "-q", "origin", "main")

    # bump
    def test_bump_levels(self):
        for level, expected in (("patch", "1.2.4"), ("minor", "1.3.0"), ("major", "2.0.0")):
            self.assertEqual(plugins.next_version("1.2.3", level), expected)

    def test_bump_changes_only_the_version_line(self):
        self.assertEqual(self.run_cli("bump", "dev", "minor", "--root", str(self.work))[0], 0)
        self.assertEqual(git(self.work, "diff", "--numstat").split()[:2], ["1", "1"])

    def test_bump_rejects_unknown_plugin(self):
        code, out = self.run_cli("bump", "nope", "minor", "--root", str(self.work))
        self.assertEqual(code, 1)
        self.assertIn("nope", out)

    # check
    def test_check_fails_when_a_changed_plugin_keeps_its_version(self):
        write(self.work / "plugins/dev/skills/feature/SKILL.md", "v2\n")
        code, out = self.run_cli("check", "--root", str(self.work))
        self.assertEqual(code, 1)
        self.assertIn("1.2.3", out)

    def test_check_sees_untracked_files(self):
        write(self.work / "plugins/dev/new.md", "new\n")
        self.assertEqual(self.run_cli("check", "--root", str(self.work))[0], 1)

    def test_check_passes_once_bumped(self):
        write(self.work / "plugins/dev/skills/feature/SKILL.md", "v2\n")
        self.run_cli("bump", "dev", "patch", "--root", str(self.work))
        self.assertEqual(self.run_cli("check", "--root", str(self.work))[0], 0)

    def test_check_fails_when_validation_fails(self):
        self.claude.failing = ("validate",)
        self.assertEqual(self.run_cli("check", "--root", str(self.work))[0], 1)

    def test_check_runs_mod_tests_and_reports_failure(self):
        write(self.work / "plugins/dev/tests/x.test.tsx", "")
        self.run_cli("bump", "dev", "patch", "--root", str(self.work))
        self.claude.failing = ("test",)
        self.assertEqual(self.run_cli("check", "--root", str(self.work))[0], 1)

    def test_check_fails_when_a_python_test_fails(self):
        write(self.work / "plugins/dev/tests/test_x.py",
              "import unittest\nclass T(unittest.TestCase):\n    def test_x(self): self.fail()\n")
        self.run_cli("bump", "dev", "patch", "--root", str(self.work))
        self.assertEqual(self.run_cli("check", "--root", str(self.work))[0], 1)

    # sync
    def test_sync_installs_the_released_version(self):
        self.release()
        code, out = self.run_cli("sync")
        self.assertEqual(code, 0, out)
        self.assertEqual((self.live / "plugins/dev/skills/feature/SKILL.md").read_text(), "v2\n")
        self.assertEqual(self.claude.installed[0]["version"], "1.3.0")

    def test_sync_never_touches_local_changes(self):
        self.release()
        write(self.live / "plugins/dev/skills/feature/SKILL.md", "mine\n")
        self.assertEqual(self.run_cli("sync")[0], 1)
        self.assertEqual((self.live / "plugins/dev/skills/feature/SKILL.md").read_text(), "mine\n")

    def test_sync_refuses_another_branch(self):
        git(self.live, "switch", "-qc", "draft")
        self.assertEqual(self.run_cli("sync")[0], 1)

    def test_sync_refuses_unpushed_commits(self):
        write(self.live / "README.md", "local\n")
        git(self.live, "add", "-A")
        git(self.live, "commit", "-qm", "local")
        self.assertEqual(self.run_cli("sync")[0], 1)

    def test_sync_fails_when_the_installed_version_did_not_move(self):
        self.release()
        self.claude.broken_update = True
        code, out = self.run_cli("sync")
        self.assertEqual(code, 1)
        self.assertIn("1.3.0", out)

    def test_sync_works_for_a_github_marketplace(self):
        self.register({"source": "github", "repo": "x/y"})
        self.assertEqual(self.run_cli("sync")[0], 0)
        self.assertIn(("plugin", "marketplace", "update", "palan"), self.claude.calls)

    # status
    def test_status_is_clean_when_up_to_date(self):
        self.assertEqual(self.run_cli("status")[0], 0)

    def test_status_reports_a_release_not_installed_yet(self):
        self.release()
        code, out = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("sync", out)

    def test_status_reports_duplicates(self):
        self.claude.installed.append(self.entry("dev@dev-local", "1.0.0", enabled=False))
        write(self.config / "skills/synced/account/feature/SKILL.md", "old\n")
        code, out = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertIn("dev@dev-local", out)
        self.assertIn("skills/synced/account/feature", out)

    def test_enabled_duplicate_is_a_problem(self):
        self.claude.installed.append(self.entry("dev@dev-local", "1.0.0"))
        self.assertEqual(self.run_cli("status")[0], 1)
        self.assertEqual(self.run_cli("sync")[0], 1)

    def test_missing_or_disabled_dev_is_a_problem(self):
        for entries in ([], [self.entry("dev@palan", "1.2.3", enabled=False)]):
            self.claude.installed = entries
            self.assertEqual(self.run_cli("status")[0], 1)
            self.assertEqual(self.run_cli("sync")[0], 1)

    def test_status_reports_a_draft_in_the_live_clone(self):
        write(self.live / "plugins/dev/skills/feature/SKILL.md", "draft\n")
        self.assertEqual(self.run_cli("status")[0], 1)
        git(self.live, "checkout", "-q", ".")
        git(self.live, "switch", "-qc", "draft")
        self.assertEqual(self.run_cli("status")[0], 1)

    def test_only_user_scope_is_managed(self):
        self.claude.installed.append({**self.entry("dev@palan", "0.0.1"), "scope": "project"})
        code, out = self.run_cli("sync")
        self.assertEqual(code, 0)
        self.assertIn("project", out)

    def test_broken_configuration_is_an_error_not_a_traceback(self):
        write(self.config / "plugins/known_marketplaces.json", "{")
        code, out = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("error:", out)

    def test_check_validates_the_marketplace_itself(self):
        self.claude.failing = (str(self.work),)
        code, out = self.run_cli("check", "--root", str(self.work))
        self.assertEqual(code, 1)
        self.assertIn("FAIL marketplace", out)

    def test_check_compares_with_the_latest_main(self):
        write(self.live / "plugins/dev/other.md", "other release\n")
        self.run_cli("bump", "dev", "minor", "--root", str(self.live))
        git(self.live, "add", "-A")
        git(self.live, "commit", "-qm", "other")
        git(self.live, "push", "-q", "origin", "main")
        write(self.work / "plugins/dev/new.md", "new\n")
        self.run_cli("bump", "dev", "minor", "--root", str(self.work))
        self.assertEqual(self.run_cli("check", "--root", str(self.work))[0], 1)


if __name__ == "__main__":
    unittest.main()
