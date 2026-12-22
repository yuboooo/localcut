"""Fresh GitHub checks at launch and offline status for source installs. Never run a pull or install into the active checkout."""
from __future__ import annotations

import argparse
import ctypes
import fcntl
import json
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from .config import REPO_ROOT as ROOT

STATE = Path.home() / "Library/Application Support/localcut/updates"
APP = Path.home() / "Applications/localcut.app"
CLI = Path.home() / ".local/bin/localcut"
COMMAND = ".venv/bin/localcut"
REMOTE = "https://github.com/yuboooo/localcut"
API = "https://api.github.com/repos/yuboooo/localcut"


def version(root):
    with (root / "pyproject.toml").open("rb") as f:
        return tomllib.load(f)["project"]["version"]


def number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
        raise ValueError("Expected a stable x.y.z version.")
    return tuple(map(int, value.split(".")))


def request(path):
    with urlopen(API + path, timeout=3) as response:
        return json.loads(response.read(2_000_000))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(data, f)
    os.replace(f.name, path)


def latest():
    # Keep successful results for offline status only. A launch always contacts GitHub.
    cache = STATE / f"latest-{version(ROOT)}.json"
    try:
        release = request("/releases/latest")
    except HTTPError as e:
        if e.code != 404:
            raise
        release = None
    result = {}
    if release and not release["draft"] and not release["prerelease"]:
        tag = release["tag_name"]
        if not isinstance(tag, str) or not tag.startswith("v"):
            raise ValueError("Expected a vX.Y.Z release tag.")
        number(tag[1:])
        result = {"latest": tag[1:], "notes": (release.get("body") or "")[:600]}
        if number(tag[1:]) > number(version(ROOT)):
            sha = request("/commits/" + tag)["sha"]
            if not re.fullmatch("[0-9a-f]{40}", sha):
                raise ValueError("Invalid release commit.")
            result["sha"] = sha
    save(cache, result)
    return result


@contextmanager
def activity(exclusive=False):
    """Share across CLI jobs and the long-lived editor backend. Never interrupt work."""
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "activity.lock").open("a") as f:
        try:
            fcntl.flock(f, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Localcut is busy. Close the editor and wait for active jobs, then retry.")
        yield


def run(root, *args, **env):
    p = subprocess.run(args, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True, timeout=1800,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **env})
    if p.returncode:
        raise RuntimeError(f"{args[0]} failed. {p.stdout[-1200:]}")
    return p.stdout.strip()


def check_source(root):
    def git(*args):
        return run(root, "git", *args)

    if git("status", "--porcelain") or git("remote", "get-url", "origin").removesuffix(".git") not in (
        REMOTE, "git@github.com:yuboooo/localcut",
    ):
        raise RuntimeError("Updates require a clean official checkout.")
    head = git("rev-parse", "HEAD")
    branch = git("branch", "--show-current")
    if branch == "main" and head == git("rev-parse", "origin/main"):
        return head
    if not branch and head == git("rev-parse", f"refs/tags/v{version(root)}^{{commit}}"):
        return head
    raise RuntimeError("Updates require synced main or an unmodified release checkout.")


def owner(app):
    with (app / "Contents/Info.plist").open("rb") as f:
        info = plistlib.load(f)
    if info["CFBundleIdentifier"] != "dev.localcut.app" or app.is_symlink():
        raise RuntimeError("Unexpected app installation.")
    if "LocalcutSource" not in info:
        raise RuntimeError("Use Software Update in the packaged app.")
    source = Path(info["LocalcutSource"])
    if info["CFBundleShortVersionString"] != version(source):
        raise RuntimeError("Rebuild the app to match the source version.")
    return source


def links(root):
    if not CLI.is_symlink() or CLI.resolve() != root / COMMAND:
        raise RuntimeError("Run the installed ~/.local/bin/localcut from a standard source install.")
    result = {str(CLI): COMMAND}
    for base in (Path.home() / ".claude", Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")):
        path = base / "skills/localcut"
        if path.is_symlink() and path.resolve() == root / "skill":
            result[str(path)] = "skill"
    return result


def read_record(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (ValueError, OSError):
        return {}


def status():
    """Local information only, including receipts written by 0.6.0 before relaunch."""
    result = {"current": version(ROOT)}
    backup = read_record(STATE / "previous.json")
    if (backup.get("new") == str(ROOT) and backup.get("app") and
            not (STATE / "pending.json").exists() and CLI.resolve() == ROOT / COMMAND):
        result["installedCommit"] = backup.get("sha")
        if "oldVersion" not in backup or (ROOT / "app/build/localcut.app").exists():
            result["needsCleanup"] = True
    for cache in STATE.glob("latest-*.json"):
        try:
            checked = cache.stat().st_mtime
            if result.get("checkedAt", 0) < checked <= time.time():
                result["checkedAt"] = checked
        except OSError:
            continue
    return result


def progress(message):
    # The app reads only these newline-delimited events. Build logs stay private to run().
    print("Step: " + message, file=sys.stderr, flush=True)


def stage(release, head, app):
    root = Path(tempfile.mkdtemp(prefix="release-", dir=STATE))
    try:
        tag = "v" + release["latest"]
        progress("Downloading release")
        run(STATE, "git", "clone", "--single-branch", "--branch", tag, REMOTE + ".git", root)
        if check_source(root) != release["sha"] or version(root) != release["latest"]:
            raise RuntimeError("Release commit or version mismatch. Check again.")
        if release.get("downgrade"):
            run(ROOT, "git", "merge-base", "--is-ancestor", release["sha"], head)
        else:
            run(root, "git", "merge-base", "--is-ancestor", head, "HEAD")
        progress("Installing Python dependencies")
        run(root, "uv", "venv", "--python", "3.12", ".venv")
        run(root, "uv", "pip", "install", "--python", ".venv/bin/python", "-e", ".")
        if not (root / "skill/SKILL.md").is_file():
            raise RuntimeError("Release is missing its agent skill.")
        progress("Compiling localcut")
        if app:
            run(root, "app/build.sh")
            bundle = root / "app/build/localcut.app"
            if owner(bundle) != root:
                raise RuntimeError("App build does not match the staged source.")
            progress("Verifying app launch")
            run(root, bundle / "Contents/MacOS/localcut", "--update-probe")
        else:
            run(root / "app", "swift", "build", "-c", "release", "--product", "localcut-engine")
        engine = root / "app/.build/release/localcut-engine"
        if not os.access(engine, os.X_OK):
            raise RuntimeError("Missing staged film engine.")
        progress("Checking the film engine and dependencies")
        run(root, root / COMMAND, "doctor", "--update", LOCALCUT_ENGINE=str(engine))
        check_source(root)
        return root
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


def swap(a, b):
    # Darwin RENAME_SWAP exchanges two non-empty bundles atomically on the same volume.
    if ctypes.CDLL(None, use_errno=True).renamex_np(os.fsencode(a), os.fsencode(b), 2):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def switch(record, forward):
    old, new = Path(record["old"]), Path(record["new"])
    source, target = (old, new) if forward else (new, old)
    if not (target / COMMAND).is_file():
        raise RuntimeError("Missing target installation.")
    for name, suffix in record["links"].items():
        path = Path(name)
        if not path.is_symlink() or path.resolve() not in (source / suffix, target / suffix):
            raise RuntimeError(f"Installation changed at {path}.")
        if path.resolve() != target / suffix:
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                link = Path(tmp) / "link"
                link.symlink_to(target / suffix)
                link.replace(path)
    if record["app"] and owner(APP) != target:
        other = new / "app/build/localcut.app"
        if owner(APP) != source or owner(other) != target:
            raise RuntimeError("App changed during update.")
        swap(APP, other)


def disposable(root, receipt):
    """Only detached, unchanged managed clones with no other local work are disposable."""
    if (root.parent != STATE or not re.fullmatch(r"release-[a-z0-9_]{8}", root.name)
            or root.is_symlink() or not (root / ".git").is_dir() or (root / ".git").is_symlink()
            or str(root) != receipt["new"] or CLI.resolve().is_relative_to(root)):
        return False
    if any(Path(p).resolve().is_relative_to(root) for p in receipt["links"]):
        return False
    if Path(run(root, "git", "rev-parse", "--show-toplevel")).resolve() != root.resolve():
        return False
    try:
        head = check_source(root)
    except RuntimeError:
        return False
    if head != receipt["sha"]:
        return False
    build = root / "app/build"
    if build.is_symlink() or (build.is_dir() and any(
            p.name not in {".metadata_never_index", "localcut.app"} for p in build.iterdir())):
        return False
    if run(root, "git", "for-each-ref", "refs/heads", "refs/stash"):
        return False
    if run(root, "git", "worktree", "list", "--porcelain").count("worktree ") != 1:
        return False
    # Respect ignored user files too. Only the generated build/cache directories may be ignored.
    ignored = run(root, "git", "status", "--porcelain", "--ignored=matching")
    return all(re.fullmatch(r"!! (?:[.]venv|app/[.]build|app/build|src/localcut[.]egg-info|src/localcut/__pycache__)/",
                            line) for line in ignored.splitlines())


def prune_builds(current, previous):
    """Delete only obsolete managed clones after the installed copy passes verification."""
    receipts = STATE / "builds"
    if (STATE / "pending.json").exists() or receipts.is_symlink():
        return
    for record in (previous, current):
        if record and Path(record["new"]).parent == STATE:
            save(receipts / (Path(record["new"]).name + ".json"), record)
    keep = {Path(current["new"])}
    for path in receipts.glob("release-*.json"):
        root = STATE / path.stem
        if root in keep or path.is_symlink():
            continue
        try:
            if disposable(root, read_record(path)):
                shutil.rmtree(root)
                path.unlink()
        except (OSError, KeyError, RuntimeError, ValueError, TypeError, subprocess.SubprocessError):
            continue  # A busy or modified checkout is safer to leave in place.


def verify_installed(record):
    """Probe the actual installed paths while the swap is still reversible."""
    new = Path(record["new"])
    if links(new) != record["links"] or check_source(new) != record["sha"]:
        raise RuntimeError("Installed links or release commit do not match.")
    run(new, CLI, "--help")
    if record["app"]:
        if owner(APP) != new:
            raise RuntimeError("Installed app does not match its source.")
        run(new, APP / "Contents/MacOS/localcut", "--update-probe")


def cleanup(record, previous):
    """The swap parked the old app inside the *new* checkout, outside the old clone."""
    if (STATE / "pending.json").exists():
        return
    new = Path(record["new"])
    old = Path(record["old"])
    if (new.parent != STATE or new.is_symlink() or new.resolve() != new or
            not re.fullmatch(r"release-[a-z0-9_]{8}", new.name) or
            CLI.resolve() != new / COMMAND or old == new):
        return
    parked = new / "app/build/localcut.app"
    if record["app"]:
        if owner(APP) != new:
            return
        if parked.exists():
            if parked.resolve() != parked or owner(parked) != old:
                raise RuntimeError("Unexpected backup bundle. Leaving it untouched.")
            run(new, "codesign", "--verify", parked)
            shutil.rmtree(parked)
    prune_builds(record, previous)


def finalize():
    """Migrate installs made by pre-0.6.3 updaters after the new app has launched."""
    with activity(), (STATE / "cleanup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        record = read_record(STATE / "previous.json")
        if (not record.get("app") or record.get("new") != str(ROOT) or
                (STATE / "pending.json").exists() or owner(APP) != ROOT or
                links(ROOT) != record["links"] or check_source(ROOT) != record["sha"]):
            return
        if "oldVersion" not in record and Path(record["old"]).is_dir():
            record["oldVersion"] = version(Path(record["old"]))
            save(STATE / "previous.json", record)
        cleanup(record, {})


def older_release(target, receipt):
    """Resolve an older published tag afresh. Rollback additionally pins the original SHA."""
    if target is None:
        if receipt.get("new") != str(ROOT) or not receipt.get("oldVersion"):
            raise RuntimeError("No previous release recorded. Specify --downgrade X.Y.Z.")
        if check_source(ROOT) != receipt["sha"]:
            raise RuntimeError("The installation has changed since the last update.")
        target = receipt["oldVersion"]
    if number(target) >= number(version(ROOT)):
        raise ValueError("Choose an older release.")
    tag = "v" + target
    info = request("/releases/tags/" + tag)
    if info["tag_name"] != tag or info["draft"] or info["prerelease"]:
        raise ValueError("Choose a published stable release.")
    sha = request("/commits/" + tag)["sha"]
    if not re.fullmatch("[0-9a-f]{40}", sha) or (receipt and sha != receipt["head"]):
        raise RuntimeError("Release commit does not match the recorded version.")
    return {"latest": target, "sha": sha, "downgrade": True}


def discard_failed(record):
    """Only remove our staged release once no installed link or app depends on it."""
    try:
        root = Path(record["new"])
        if root == ROOT or (record["app"] and owner(APP) != Path(record["old"])):
            return
        if disposable(root, record):
            shutil.rmtree(root)
    except (OSError, ValueError, KeyError, RuntimeError, TypeError, subprocess.SubprocessError):
        print("Kept an unverified staging directory.", file=sys.stderr)


def apply(release=None, require_app=False, downgrade=None):
    journal = STATE / "pending.json"
    backup = STATE / "previous.json"
    with activity(exclusive=True):
        if journal.exists():
            interrupted = json.loads(journal.read_text())
            switch(interrupted, False)
            journal.unlink()
            discard_failed(interrupted)
            raise SystemExit("Recovered the previous installation. Retry the update.")
        head = check_source(ROOT)
        current = links(ROOT)
        if release is None:
            release = older_release(downgrade, read_record(backup) if downgrade is None else {})
        app = APP.exists()
        if (app and owner(APP) != ROOT) or (require_app and not app):
            raise RuntimeError("The installed app and command must belong to the same checkout.")
        previous = read_record(backup)
        new = stage(release, head, app)
        record = dict(old=str(ROOT), oldVersion=version(ROOT), new=str(new), app=app,
                      links=current, head=head, sha=release["sha"])
        try:
            if check_source(ROOT) != head or links(ROOT) != current or APP.exists() != app:
                raise RuntimeError("Installation changed while building.")
            progress("Installing verified update")
            save(journal, record)
        except BaseException:
            discard_failed(record)
            raise
        try:
            switch(record, True)
            progress("Verifying installed release")
            verify_installed(record)
            save(backup, record)
        except BaseException:
            switch(record, False)
            journal.unlink()
            discard_failed(record)
            raise
        journal.unlink()
        progress("Cleaning up older builds")
        try:
            if release.get("downgrade"):
                save(STATE / "rolled-back.json", head)
            else:
                (STATE / "rolled-back.json").unlink(missing_ok=True)
            cleanup(record, previous)
        except (OSError, KeyError, TypeError, ValueError, RuntimeError, subprocess.SubprocessError):
            print("Some previous builds were kept.", file=sys.stderr)


def main(argv):
    p = argparse.ArgumentParser(prog="localcut update", description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="show installed version and last successful check offline")
    mode.add_argument("--check", action="store_true", help="refresh stable release information")
    mode.add_argument("--rollback", action="store_true", help="download and rebuild the previous release from GitHub")
    mode.add_argument("--downgrade", metavar="X.Y.Z", help="download and rebuild an older stable release")
    mode.add_argument("--finalize", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--install", metavar="SHA", help="install only this approved latest release commit")
    p.add_argument("--startup", action="store_true", help="check on launch, skipping a rolled-back build")
    p.add_argument("--cached", dest="startup", action="store_true", help=argparse.SUPPRESS)  # older apps
    p.add_argument("--json", action="store_true", help="machine-readable check result")
    p.add_argument("--app", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    if os.environ.get("LOCALCUT_PACKAGED") == "1" and not args.status:
        p.error("Use Check for Updates in the packaged Mac app.")
    if args.startup and not args.check:
        p.error("--startup requires --check")
    if args.status:
        info = status()
        if args.json:
            print(json.dumps(info))
        else:
            checked = time.ctime(info["checkedAt"]) if "checkedAt" in info else "Never"
            print(f"Installed {info['current']} · Last checked: {checked}")
        return
    if args.json and not args.check:
        p.error("--json requires --check or --status")
    try:
        if args.finalize:
            finalize()
            return
        if args.rollback or args.downgrade is not None:
            apply(downgrade=args.downgrade)
            print("Installed the older release. Restart your agent.")
            return
        current = version(ROOT)
        # One deadline covers DNS, the release request and the optional commit lookup.
        if args.check:
            def expired(signum, frame):
                raise TimeoutError("GitHub did not respond within three seconds.")
            previous = signal.signal(signal.SIGALRM, expired)
            signal.alarm(3)
        try:
            release = latest()
        finally:
            if args.check:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous)
        available = number(release.get("latest", current)) > number(current)
        if args.startup and available and (STATE / "rolled-back.json").exists():
            available = release.get("sha") != json.loads((STATE / "rolled-back.json").read_text())
        if args.json:
            checked = (STATE / f"latest-{current}.json").stat().st_mtime
            print(json.dumps(dict(current=current, available=available, checkedAt=checked, **release)))
            return
        if args.install and (not available or args.install != release.get("sha")):
            p.error("Release changed. Check again before installing.")
        if not available:
            print(f"No newer stable release found (installed {current}).")
            return
        print(f"Available: {current} → {release['latest']}\n{REMOTE}/releases/tag/v{release['latest']}")
        if args.check:
            return
        if not args.install and (not sys.stdin.isatty() or input("Build and install? [y/N] ").lower() not in ("y", "yes")):
            raise SystemExit("No changes. Use --check --json and --install SHA after approval.")
        apply(release, args.app)
        print("Updated. Restart your agent to load the new skill.")
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as e:
        raise SystemExit(f"Update failed: {e}") from e
