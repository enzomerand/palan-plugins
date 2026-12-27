#!/usr/bin/env python3
"""Release, install and verify the plugins of the `palan` marketplace.

  plugins.py status                               installed vs published, duplicates
  plugins.py bump <plugin> <patch|minor|major>    raise a plugin's version
  plugins.py check                                every gate, before merging
  plugins.py sync                                 install what is on main, then verify

`bump` and `check` take --root <worktree>. Exit code 0 means nothing is wrong.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MARKETPLACE = "palan"
MANIFEST = ".claude-plugin/plugin.json"


class Failure(Exception):
    """An expected problem, shown to the caller without a traceback."""


def run(*cmd, cwd=None):
    try:
        done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise Failure(f"command not found: {cmd[0]}") from None
    return done.returncode, (done.stdout + done.stderr if done.returncode else done.stdout).strip()


def run_claude(*args):
    return run("claude", *args)


def git(root, *args):
    code, out = run("git", "-C", str(root), *args)
    if code:
        raise Failure(f"git {' '.join(args)}: {out}")
    return out


def tail(text, lines=15):
    return "\n".join(text.splitlines()[-lines:])


# --- what the marketplace holds -------------------------------------------------

def marketplace(config):
    """The marketplace folder, and whether it is a local clone we own (directory source)."""
    path = config / "plugins/known_marketplaces.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    if MARKETPLACE not in known:
        raise Failure(f"marketplace {MARKETPLACE} is not registered")
    entry = known[MARKETPLACE]
    return Path(entry["installLocation"]), entry["source"]["source"] == "directory"


def catalog(root):
    """Plugin name -> its folder, relative to root."""
    data = json.loads((root / ".claude-plugin/marketplace.json").read_text())
    return {p["name"]: Path(p["source"]) for p in data["plugins"]}


def version_of(manifest_text):
    return json.loads(manifest_text)["version"]


def source_version(root, folder):
    return version_of((root / folder / MANIFEST).read_text())


def as_tuple(version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise Failure(f"not a MAJOR.MINOR.PATCH version: {version}")
    return tuple(map(int, version.split(".")))


def next_version(version, level):
    major, minor, patch = as_tuple(version)
    return {"major": f"{major + 1}.0.0",
            "minor": f"{major}.{minor + 1}.0",
            "patch": f"{major}.{minor}.{patch + 1}"}[level]


def installed(claude):
    code, out = claude("plugin", "list", "--json")
    if code:
        raise Failure(f"claude plugin list: {tail(out)}")
    return json.loads(out)


def split_id(entry):
    name, _, market = entry["id"].partition("@")
    return name, market


def outdated(root, entries):
    """Our installed plugins whose version differs from the one in root."""
    plugins, problems = catalog(root), []
    for entry in entries:
        name, market = split_id(entry)
        if market == MARKETPLACE and name in plugins:
            expected = source_version(root, plugins[name])
            if entry["version"] != expected:
                problems.append(f"{entry['id']} ({entry['scope']}): installed {entry['version']}, "
                                f"expected {expected}")
    return problems


# --- commands -------------------------------------------------------------------

def status(config, claude):
    root, local = marketplace(config)
    plugins, entries = catalog(root), installed(claude)
    for entry in entries:
        name, market = split_id(entry)
        if market == MARKETPLACE:
            print(f"{entry['id']} {entry['version']} {'enabled' if entry['enabled'] else 'disabled'}")
        elif name in plugins:
            state = "ENABLED" if entry["enabled"] else "disabled"
            print(f"duplicate: {entry['id']} {entry['version']} ({state})")
    skills = {s.parent.name for folder in plugins.values() for s in (root / folder).glob("skills/*/SKILL.md")}
    for skill in sorted((config / "skills/synced").glob("*/*")):
        if skill.name in skills:
            print(f"duplicate: {skill.relative_to(config)} (comes from the claude.ai account)")

    problems = outdated(root, entries)
    if local:
        git(root, "fetch", "-q", "origin", "main")
        behind = int(git(root, "rev-list", "--count", "HEAD..origin/main"))
        if behind:
            problems.append(f"{root} is {behind} commit(s) behind origin/main")
    for problem in problems:
        print(f"to fix with sync: {problem}")
    return 1 if problems else 0


def bump(root, name, level):
    plugins = catalog(root)
    if name not in plugins:
        raise Failure(f"unknown plugin {name}, expected one of: {', '.join(plugins)}")
    path = root / plugins[name] / MANIFEST
    text = path.read_text()
    old = version_of(text)
    new = next_version(old, level)
    path.write_text(re.sub(r'("version"\s*:\s*")[^"]*', rf"\g<1>{new}", text, count=1))
    print(f"{name} {old} -> {new}")
    return 0


def missing_bump(root, base, folder):
    """Why this plugin cannot be released as is, or None."""
    changed = (git(root, "diff", "--name-only", base, "--", str(folder))
               + git(root, "ls-files", "--others", "--exclude-standard", "--", str(folder)))
    if not changed:
        return None
    code, before = run("git", "-C", str(root), "show", f"{base}:{(folder / MANIFEST).as_posix()}")
    if code:
        return None  # new plugin
    old, new = version_of(before), source_version(root, folder)
    if as_tuple(new) <= as_tuple(old):
        return f"changed since main but its version is still {new} (main: {old})"
    return None


def check_plugin(root, base, folder, claude):
    """Run every gate of one plugin and return what is wrong."""
    path, problems = root / folder, []
    gates = {"validate": lambda: claude("plugin", "validate", str(path))}
    if any(path.rglob("*.test.ts*")):
        gates["mod tests"] = lambda: claude("plugin", "test", str(path))
    if any((path / "tests").glob("test_*.py")):
        gates["python tests"] = lambda: run(
            sys.executable, "-B", "-m", "unittest", "discover", "-s", str(path / "tests"))
    for label, gate in gates.items():
        code, out = gate()
        if code:
            problems.append(f"{label}:\n{tail(out)}")
    reason = missing_bump(root, base, folder)
    return problems + [reason] if reason else problems


def check(root, claude):
    git(root, "fetch", "-q", "origin", "main")
    base = git(root, "merge-base", "HEAD", "origin/main")
    plugins = catalog(root)
    # Plugins do not depend on each other here, so their gates run side by side.
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda folder: check_plugin(root, base, folder, claude), plugins.values()))
    for (name, folder), problems in zip(plugins.items(), results):
        print(f"{'FAIL' if problems else 'ok'} {name} {source_version(root, folder)}")
        for problem in problems:
            print(f"  {problem}")
    return 1 if any(results) else 0


def fast_forward(root):
    """Bring the live clone to origin/main, or refuse: it may hold someone's work."""
    branch = git(root, "branch", "--show-current")
    if branch != "main":
        raise Failure(f"{root} is on {branch or 'a detached HEAD'}, expected main")
    if git(root, "status", "--porcelain"):
        raise Failure(f"{root} has uncommitted changes")
    git(root, "fetch", "-q", "origin", "main")
    if git(root, "rev-list", "origin/main..HEAD"):
        raise Failure(f"{root} has commits that are not on origin/main")
    git(root, "merge", "-q", "--ff-only", "origin/main")


def sync(config, claude):
    root, local = marketplace(config)
    if local:
        fast_forward(root)
    code, out = claude("plugin", "marketplace", "update", MARKETPLACE)
    if code:
        raise Failure(f"marketplace update: {tail(out)}")
    for entry in installed(claude):
        if split_id(entry)[1] == MARKETPLACE:
            code, out = claude("plugin", "update", entry["id"], "--scope", entry["scope"])
            if code:
                raise Failure(f"{entry['id']}: {tail(out)}")
    problems = outdated(root, installed(claude))
    if problems:
        raise Failure("still outdated after the update: " + "; ".join(problems))
    return status(config, claude)


def main(argv=None, config=None, claude=run_claude):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    commands.add_parser("sync")
    bump_parser = commands.add_parser("bump")
    bump_parser.add_argument("plugin")
    bump_parser.add_argument("level", choices=("patch", "minor", "major"))
    for sub in (bump_parser, commands.add_parser("check")):
        sub.add_argument("--root", type=Path, required=True)
    args = parser.parse_args(argv)
    config = config or Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        if args.command == "status":
            return status(config, claude)
        if args.command == "sync":
            return sync(config, claude)
        root = args.root.resolve()
        return bump(root, args.plugin, args.level) if args.command == "bump" else check(root, claude)
    except Failure as failure:
        print(f"error: {failure}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
