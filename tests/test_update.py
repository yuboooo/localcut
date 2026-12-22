"""Offline release checks and isolated source-install transactions."""
import json
import sys
from pathlib import Path
from urllib.error import HTTPError

import pytest

from localcut import update as u

SHA = "a" * 40


@pytest.fixture
def install(tmp_path, monkeypatch):
    root = tmp_path / "source"
    new = tmp_path / "release"
    for folder, version in ((root, "1.9.0"), (new, "1.10.0")):
        (folder / u.COMMAND).parent.mkdir(parents=True)
        (folder / u.COMMAND).touch()
        (folder / "skill").mkdir()
        (folder / "pyproject.toml").write_text(f'[project]\nversion="{version}"')
    monkeypatch.setattr(u, "STATE", tmp_path / "updates")
    monkeypatch.setattr(u, "APP", tmp_path / "localcut.app")
    monkeypatch.setattr(u, "ROOT", root)
    monkeypatch.setattr(u, "CLI", tmp_path / "localcut")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    u.CLI.symlink_to(root / u.COMMAND)
    skill = tmp_path / "codex/skills/localcut"
    skill.parent.mkdir(parents=True)
    skill.symlink_to(root / "skill")
    return root, new, skill


def feed(path):
    if path == "/releases/latest":
        return dict(tag_name="v1.10.0", draft=False, prerelease=False)
    assert path == "/commits/v1.10.0"
    return {"sha": SHA}


def test_fresh_launch_and_approval(install, monkeypatch, capsys):
    monkeypatch.setattr(u, "request", feed)
    u.main(["--check", "--json"])
    assert json.loads(capsys.readouterr().out)["sha"] == SHA
    calls = []
    def newer(path):
        calls.append(path)
        return {**feed(path), "tag_name": "v1.11.0"} if path == "/releases/latest" else {"sha": "b" * 40}
    monkeypatch.setattr(u, "request", newer)
    for flag in ("--startup", "--cached"):
        u.main(["--check", flag, "--json"])
        assert json.loads(capsys.readouterr().out)["latest"] == "1.11.0"
    assert calls == ["/releases/latest", "/commits/v1.11.0"] * 2
    monkeypatch.setattr(u, "request", feed)
    with pytest.raises(SystemExit, match="2"):
        u.main(["--install", "b" * 40])
    assert u.CLI.resolve() == install[0] / u.COMMAND


@pytest.mark.parametrize("key", ["draft", "prerelease"])
def test_only_stable(install, monkeypatch, key):
    monkeypatch.setattr(u, "request", lambda path: {**feed(path), key: True})
    assert u.latest() == {}


def test_no_releases_and_network_failure(install, monkeypatch):
    def missing(path):
        raise HTTPError(path, 404, "missing", {}, None)
    monkeypatch.setattr(u, "request", missing)
    assert u.latest() == {}
    monkeypatch.setattr(u, "request", lambda path: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(TimeoutError):
        u.latest()


def test_malformed_release(install, monkeypatch):
    monkeypatch.setattr(u, "request", lambda path: {**feed(path), "tag_name": "v1/../../main"})
    with pytest.raises(ValueError):
        u.latest()


def test_busy_editor(install):
    with u.activity(), pytest.raises(SystemExit, match="busy"):
        u.apply({"sha": SHA})


def test_development_branch(install, monkeypatch):
    def git(root, *args):
        return {"status": "", "remote": u.REMOTE, "rev-parse": SHA, "branch": "feature"}[args[1]]
    monkeypatch.setattr(u, "run", git)
    with pytest.raises(RuntimeError, match="synced main"):
        u.check_source(install[0])


def test_install_and_online_rollback(install, monkeypatch, capsys):
    root, new, skill = install
    prior = "c" * 40
    monkeypatch.setattr(u, "check_source", lambda p: SHA if p == new else prior)
    monkeypatch.setattr(u, "run", lambda *args: "")
    stages = []
    def stage(release, head, app):
        stages.append(release)
        return new if len(stages) == 1 else root
    monkeypatch.setattr(u, "stage", stage)
    u.apply({"sha": SHA})
    assert u.CLI.resolve() == new / u.COMMAND and skill.resolve() == new / "skill"
    monkeypatch.setattr(u, "ROOT", new)
    def previous(path):
        return {"sha": prior} if path.startswith("/commits/") else dict(
            tag_name="v1.9.0", prerelease=False, draft=False)
    monkeypatch.setattr(u, "request", previous)
    u.apply()
    assert stages[-1] == {"latest": "1.9.0", "sha": prior, "downgrade": True}
    assert u.CLI.resolve() == root / u.COMMAND and skill.resolve() == root / "skill"
    monkeypatch.setattr(u, "ROOT", root)
    monkeypatch.setattr(u, "request", feed)
    u.main(["--check", "--startup", "--json"])
    assert not json.loads(capsys.readouterr().out)["available"]
    u.main(["--check", "--json"])
    assert json.loads(capsys.readouterr().out)["available"]


def test_swap_failure_restores_links(install, monkeypatch):
    root, new, skill = install
    u.APP.mkdir()
    monkeypatch.setattr(u, "check_source", lambda p: SHA)
    monkeypatch.setattr(u, "stage", lambda *args: new)
    monkeypatch.setattr(u, "owner", lambda path: root if path == u.APP else new)
    def fail(*args):
        raise OSError("swap failed")
    monkeypatch.setattr(u, "swap", fail)
    with pytest.raises(OSError, match="swap failed"):
        u.apply({"sha": SHA})
    assert u.CLI.resolve() == root / u.COMMAND and skill.resolve() == root / "skill"
    assert not (u.STATE / "pending.json").exists()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS bundle exchange")
def test_real_swap(tmp_path):
    a, b = tmp_path / "installed", tmp_path / "staged"
    a.mkdir()
    b.mkdir()
    (a / "old").touch()
    (b / "new").touch()
    u.swap(a, b)
    assert (a / "new").exists() and (b / "old").exists()


def test_build_failure_keeps_original_and_cleans_staging(install, monkeypatch):
    root, _, skill = install
    monkeypatch.setattr(u, "check_source", lambda p: SHA)
    def fail_build(path, *args, **env):
        if args[0] == "git" and args[1] == "clone":
            (args[-1] / "pyproject.toml").write_text('[project]\nversion="1.10.0"')
        if args[0] == "uv":
            raise RuntimeError("build failed")
    monkeypatch.setattr(u, "run", fail_build)
    with pytest.raises(RuntimeError, match="build failed"):
        u.apply({"sha": SHA, "latest": "1.10.0"})
    assert u.CLI.resolve() == root / u.COMMAND and skill.resolve() == root / "skill"
    assert not list(u.STATE.glob("release-*"))


def test_interrupted_switch_recovers_old_command(install):
    root, new, skill = install
    record = dict(old=str(root), new=str(new), app=False, links=u.links(root))
    u.save(u.STATE / "pending.json", record)
    u.CLI.unlink()
    u.CLI.symlink_to(new / u.COMMAND)
    with pytest.raises(SystemExit, match="Recovered"):
        u.apply()
    assert u.CLI.resolve() == root / u.COMMAND and skill.resolve() == root / "skill"


def test_dirty_checkout_and_unrelated_link(install, monkeypatch):
    root, _, skill = install
    monkeypatch.setattr(u, "run", lambda *args: " M README.md")
    with pytest.raises(RuntimeError, match="clean"):
        u.check_source(root)
    skill.unlink()
    skill.symlink_to(root / "unrelated")
    assert str(skill) not in u.links(root)


def test_changed_tag_rejected_before_build(install, monkeypatch):
    root, _, _ = install
    monkeypatch.setattr(u, "check_source", lambda p: "b" * 40)
    def clone_only(path, *args):
        assert args[:2] == ("git", "clone")
    monkeypatch.setattr(u, "run", clone_only)
    with pytest.raises(RuntimeError, match="mismatch"):
        u.apply({"sha": SHA, "latest": "1.10.0"})
    assert u.CLI.resolve() == root / u.COMMAND


def test_status_is_offline_and_preserves_cached_time(install, monkeypatch, capsys):
    monkeypatch.setattr(u, "request", feed)
    u.main(["--check", "--json"])
    first = json.loads(capsys.readouterr().out)["checkedAt"]
    monkeypatch.setattr(u, "request", lambda path: (_ for _ in ()).throw(TimeoutError("offline")))
    with pytest.raises(SystemExit, match="offline"):
        u.main(["--check", "--startup", "--json"])
    assert not capsys.readouterr().out
    u.main(["--status", "--json"])
    info = json.loads(capsys.readouterr().out)
    assert info == {"current": "1.9.0", "checkedAt": first}


def test_deadline_covers_both_requests(install, monkeypatch):
    alarms = []
    monkeypatch.setattr(u.signal, "alarm", alarms.append)
    original = u.signal.getsignal(u.signal.SIGALRM)

    def slow_commit(path):
        assert alarms == [3]
        if path.startswith("/commits/"):
            u.signal.raise_signal(u.signal.SIGALRM)
        return feed(path)

    monkeypatch.setattr(u, "request", slow_commit)
    with pytest.raises(SystemExit, match="three seconds"):
        u.main(["--check", "--startup", "--json"])
    assert alarms == [3, 0]
    assert u.signal.getsignal(u.signal.SIGALRM) == original
    assert "checkedAt" not in u.status()


def test_legacy_app_receipt_requires_completed_switch(install):
    old, new, _ = install
    receipt = {"new": str(old), "sha": SHA, "app": True}
    u.save(u.STATE / "previous.json", receipt)
    assert u.status()["installedCommit"] == SHA
    u.save(u.STATE / "pending.json", receipt)
    assert "installedCommit" not in u.status()
    (u.STATE / "pending.json").unlink()
    u.save(u.STATE / "previous.json", {**receipt, "new": str(new)})
    assert "installedCommit" not in u.status()


def test_progress_stops_on_failed_build(install, monkeypatch, capsys):
    monkeypatch.setattr(u, "check_source", lambda p: SHA)

    def fail_compile(root, *args, **env):
        if args[:2] == ("git", "clone"):
            (args[-1] / "pyproject.toml").write_text('[project]\nversion="1.10.0"')
            (args[-1] / "skill").mkdir()
            (args[-1] / "skill/SKILL.md").touch()
        if args[0] == "swift":
            raise RuntimeError("compile failed")

    monkeypatch.setattr(u, "run", fail_compile)
    with pytest.raises(RuntimeError, match="compile failed"):
        u.apply({"sha": SHA, "latest": "1.10.0"})
    assert capsys.readouterr().err.splitlines() == [
        "Step: Downloading release", "Step: Installing Python dependencies", "Step: Compiling localcut"
    ]


def managed_clone(name):
    folder = u.STATE / name
    folder.mkdir(parents=True)

    def git(*args):
        return u.run(folder, "git", *args)

    git("init", "-b", "main")
    git("remote", "add", "origin", u.REMOTE)
    (folder / "pyproject.toml").write_text('[project]\nversion="1.0.0"')
    (folder / ".gitignore").write_text(".venv/\napp/build/\n*.private\n")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "release")
    git("tag", "v1.0.0")
    git("checkout", "--detach", "v1.0.0")
    git("branch", "-d", "main")
    (folder / ".venv").mkdir()
    (folder / ".venv/bin").mkdir()
    receipt = {"new": str(folder), "sha": git("rev-parse", "HEAD"), "links": {str(u.CLI): u.COMMAND}}
    u.save(u.STATE / "builds" / (name + ".json"), receipt)
    return folder, receipt


def test_prune_retains_only_active_and_unknown_builds(install):
    original = install[0]
    stale, _ = managed_clone("release-aaaaaaaa")
    rollback, previous = managed_clone("release-bbbbbbbb")
    active, current = managed_clone("release-cccccccc")
    unknown = u.STATE / "release-dddddddd"
    unknown.mkdir()
    current["old"] = str(rollback)
    u.save(u.STATE / "pending.json", current)
    u.prune_builds(current, previous)
    assert stale.is_dir()
    (u.STATE / "pending.json").unlink()
    u.prune_builds(current, previous)
    assert not stale.exists()
    assert not rollback.exists()
    assert all(p.is_dir() for p in (original, active, unknown))


def test_disposable_refuses_user_work_and_redirects(install):
    folder, record = managed_clone("release-aaaaaaaa")
    assert u.disposable(folder, record)
    assert not u.disposable(folder, {**record, "sha": "0" * 40})
    other = u.STATE / "release-bbbbbbbb"
    other.symlink_to(folder)
    assert not u.disposable(other, {**record, "new": str(other)})
    for file in ("notes", "notes.private"):
        (folder / file).touch()
        assert not u.disposable(folder, record)
        (folder / file).unlink()
    u.run(folder, "git", "branch", "work")
    assert not u.disposable(folder, record)


def test_installed_probe_failure_restores_links_before_cleanup(install, monkeypatch):
    root, new, skill = install
    monkeypatch.setattr(u, "check_source", lambda path: SHA)
    monkeypatch.setattr(u, "stage", lambda *args: new)
    monkeypatch.setattr(u, "cleanup", lambda *args: pytest.fail("premature cleanup"))

    def probe(record):
        assert u.CLI.resolve() == new / u.COMMAND
        assert (u.STATE / "pending.json").exists()
        raise RuntimeError("installed launch failed")

    monkeypatch.setattr(u, "verify_installed", probe)
    with pytest.raises(RuntimeError, match="installed launch failed"):
        u.apply({"sha": SHA})
    assert u.CLI.resolve() == root / u.COMMAND and skill.resolve() == root / "skill"
    assert not (u.STATE / "pending.json").exists()


def test_migrate_legacy_app_removes_parked_bundle_and_old_clone(install, monkeypatch):
    old, _ = managed_clone("release-aaaaaaaa")
    new, record = managed_clone("release-bbbbbbbb")
    monkeypatch.setattr(u, "ROOT", new)
    u.CLI.unlink()
    (new / u.COMMAND).parent.mkdir(exist_ok=True, parents=True)
    (new / u.COMMAND).touch()
    u.CLI.symlink_to(new / u.COMMAND)
    parked = new / "app/build/localcut.app"
    parked.mkdir(parents=True)
    record.update(old=str(old), app=True)
    u.save(u.STATE / "previous.json", record)
    monkeypatch.setattr(u, "owner", lambda p: new if p == u.APP else old)
    orig = u.run
    monkeypatch.setattr(u, "run", lambda root, *args: None if args[0] == "codesign" else orig(root, *args))
    assert u.status()["needsCleanup"]
    u.finalize()
    assert not parked.exists() and not old.exists() and new.is_dir()
    assert u.read_record(u.STATE / "previous.json")["oldVersion"] == "1.0.0"
    assert "needsCleanup" not in u.status()
    u.finalize()


def test_reject_downgrade_to_moved_or_invalid_tag(install, monkeypatch):
    root = install[0]
    monkeypatch.setattr(u, "check_source", lambda p: SHA)
    monkeypatch.setattr(u, "request", lambda path: dict(
        tag_name="v1.0.0", prerelease=False, draft=False, sha="b" * 40))
    with pytest.raises(RuntimeError, match="commit"):
        u.older_release(None, dict(new=str(root), oldVersion="1.0.0", head="c" * 40, sha=SHA))
    with pytest.raises(ValueError):
        u.older_release("../main", {})
    with pytest.raises(ValueError):
        u.older_release("1.9.0", {})
    assert u.older_release("1.0.0", {})["downgrade"]


def test_failed_release_removed_only_after_restoring_app(install, monkeypatch):
    root, _, skill = install
    new, receipt = managed_clone("release-aaaaaaaa")
    (new / u.COMMAND).touch()
    u.APP.mkdir()
    parked = new / "app/build/localcut.app"
    parked.mkdir(parents=True)
    (u.APP / "source").write_text(str(root))
    (parked / "source").write_text(str(new))

    def exchange(a, b):
        tmp = a.parent / "tmp"
        a.rename(tmp)
        b.rename(a)
        tmp.rename(b)

    monkeypatch.setattr(u, "swap", exchange)
    monkeypatch.setattr(u, "owner", lambda path: Path((path / "source").read_text()))
    original = u.check_source
    monkeypatch.setattr(u, "check_source", lambda path: "old" if path == root else original(path))
    monkeypatch.setattr(u, "stage", lambda *args: new)

    def failed(record):
        assert u.owner(u.APP) == new
        raise RuntimeError("failed probe")

    monkeypatch.setattr(u, "verify_installed", failed)
    with pytest.raises(RuntimeError, match="failed probe"):
        u.apply({"sha": receipt["sha"]})
    assert u.owner(u.APP) == root and not new.exists()
    assert u.CLI.resolve() == root / u.COMMAND and skill.resolve() == root / "skill"


def test_packaged_update_cannot_switch_source(monkeypatch, capsys):
    monkeypatch.setenv("LOCALCUT_PACKAGED", "1")
    with pytest.raises(SystemExit) as exc:
        u.main(["--install", SHA])
    assert exc.value.code == 2
    assert "packaged Mac app" in capsys.readouterr().err


def test_source_update_rejects_packaged_bundle(tmp_path):
    import plistlib
    contents = tmp_path / "Contents"
    contents.mkdir()
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "dev.localcut.app"}))
    with pytest.raises(RuntimeError, match="Software Update"):
        u.owner(tmp_path)
