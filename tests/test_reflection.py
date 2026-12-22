"""Opt-in, isolation, output capabilities and fencing of the idle CLI worker. No provider calls."""
import json

import pytest

from localcut import config, feedback, history, reflection, taste
from localcut.layout import Layout


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USER_DIR", tmp_path / "home")
    L = Layout(tmp_path / "edit")
    L.edit.mkdir()
    L.project_toml.touch()
    for name, end in (("secret", 3), ("alternate", 6)):
        path = L.cut_file(name)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"segments": [{"src": "PRIVATE", "in": 0, "out": end}]}))
    return L


def change(L):
    feedback.record(L, "secret", [dict(src="PRIVATE", **{"in": 0, "out": 4})],
                    [dict(src="PRIVATE", **{"in": 0, "out": 3})], origin="edit")


def test_isolation_and_pending_only(project, monkeypatch):
    change(project)
    before = project.cut_file("secret").read_bytes()
    def model(agent, packet, cancelled):
        assert "secret" not in packet and "PRIVATE" not in packet and str(project.edit) not in packet
        assert json.loads(packet)["comparisons"]
        assert reflection.run(project, agent, enabled=True) == {"state": "busy"}
        return dict(note="Possible pacing shift.", proposal=dict(text="Trim", context="Opening",
                                                                 reason="Tentative", batches=["b1"]))
    monkeypatch.setattr(reflection, "_invoke", model)
    assert reflection.run(project, "codex")["state"] == "disabled"
    assert reflection.run(project, "codex", enabled=True)["proposed"]
    assert reflection.run(project, "claude", enabled=True)["state"] == "idle"
    assert project.cut_file("secret").read_bytes() == before
    assert taste.handle(project, {})["items"][0]["status"] == "pending"
    assert not taste.handle(project, dict(action="active"))["items"]
    assert reflection.current(project, history.snapshot(project)["fingerprint"])
    change(project)
    assert not reflection.current(project, history.snapshot(project)["fingerprint"])


def test_legacy_without_feedback(project, monkeypatch):
    monkeypatch.setattr(reflection, "_invoke", lambda *_: dict(note="Different trims.", proposal=None))
    assert reflection.run(project, "claude", enabled=True) == {"state": "done", "proposed": False}
    assert not project.taste_db.exists()


@pytest.mark.parametrize("scenario", ["forged", "stale", "disabled", "cancelled", "timeout"])
def test_no_write_on_interrupt_or_bad_output(project, monkeypatch, scenario):
    change(project)
    stopped = False
    def model(*args):
        nonlocal stopped
        if scenario == "forged":
            return dict(note="", proposal=dict(action="confirm", scope="global", batches=["b1"]))
        if scenario == "timeout":
            raise TimeoutError
        if scenario == "stale":
            change(project)
        if scenario == "disabled":
            feedback.set_enabled(project, False)
        stopped = scenario == "cancelled"
        return dict(note="Stale", proposal=None)
    monkeypatch.setattr(reflection, "_invoke", model)
    def attempt():
        return reflection.run(project, "codex", enabled=True, cancelled=lambda: stopped)
    if scenario == "forged":
        with pytest.raises(ValueError):
            attempt()
    else:
        assert attempt()["state"] in {"cancelled", "timeout"}
    assert not project.taste_db.exists() and not (project.app_state / "reflection.json").exists()
    if scenario == "disabled":
        assert attempt()["state"] == "disabled"
    else:
        assert history.snapshot(project)["pending"]


def test_budget_includes_failures(project, monkeypatch):
    def fail(*args):
        raise TimeoutError
    monkeypatch.setattr(reflection, "_invoke", fail)
    for _ in range(3):
        change(project)
        assert reflection.run(project, "claude", enabled=True)["state"] == "timeout"
        assert reflection.run(project, "codex", enabled=True)["state"] == "budget"
    change(project)
    assert reflection.run(project, "codex", enabled=True)["state"] == "budget"


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_cli_isolated_and_cancellable(project, tmp_path, monkeypatch, agent):
    # Only an executable fixture is on PATH.
    exe = tmp_path / agent
    monkeypatch.setenv("PATH", str(tmp_path))
    exe.write_text("""#!/bin/sh
case "$*" in
    *--sandbox*read-only*approval_policy*never*shell_tool*hooks*plugins*apps*) ;;
    *--safe-mode*--restricted*--strict-mcp-config*--tools*--permission-mode*dontAsk*) ;;
    *) exit 2 ;;
esac
printf '%s' '{"note":"ok","proposal":null}'
""")
    exe.chmod(0o700)
    assert reflection._invoke(agent, "{}", lambda: False)["note"] == "ok"
    exe.write_text("#!/bin/sh\nexec /bin/sleep 10\n")
    with pytest.raises(TimeoutError):
        reflection._invoke(agent, "{}", lambda: True)


def test_sigterm_cancels_cli_and_child(project, tmp_path):
    import os
    import subprocess
    import sys
    import time

    pid = tmp_path / "worker"
    exe = tmp_path / "codex"
    exe.write_text('#!/bin/sh\necho $$ > "$MARK"\nexec /bin/sleep 12\n')
    exe.chmod(0o700)
    args = [sys.executable, "-m", "localcut.cli", "reflect", "--enabled",
            "--agent", "codex", "--edit-dir", str(project.edit)]
    env = dict(os.environ, PATH=str(tmp_path), MARK=str(pid), LOCALCUT_HOME=str(config.USER_DIR))
    with subprocess.Popen(args, stdout=subprocess.PIPE, env=env) as child:
        try:
            for _ in range(100):
                if pid.exists() and pid.read_text().strip():
                    break
                time.sleep(.05)
            assert pid.exists()
        finally:
            if child.poll() is None:
                child.terminate()
        output = child.communicate(timeout=4)[0]
    assert json.loads(output)["state"] == "cancelled"
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)
    assert not (project.app_state / "reflection.json").exists()


def test_no_repeat_spend_on_same_revision(project, monkeypatch):
    now = [100000.0]
    monkeypatch.setattr(reflection.time, "time", lambda: now[0])
    def fail(*args):
        raise TimeoutError
    monkeypatch.setattr(reflection, "_invoke", fail)
    assert reflection.run(project, "codex", enabled=True)["state"] == "timeout"
    now[0] += 3600
    assert reflection.run(project, "codex", enabled=True)["state"] == "budget"
    now[0] += 86400
    assert reflection.run(project, "codex", enabled=True)["state"] == "timeout"


def test_review_to_notebook_and_back_to_agent(project, monkeypatch, tmp_path):
    """Exercise app review, idle subprocess, notebook and prompt without a live account."""
    from localcut import app_api, creative_context
    monkeypatch.setattr(app_api, "state", lambda *a, **kw: {})
    baseline = [{"src": "PRIVATE.mov", "in": 0, "out": 4}]
    app_api.set_baseline(project, "main", baseline)
    for end in (5, 6):
        proposal = [dict(baseline[0], out=end), dict(baseline[0], src="unused.mov")]
        app_api.write_cut(project, "main", {"segments": proposal})
        app_api.resolve(project, "main", {"kept": ["c1"], "rejected": ["c2"]})
    assert {e["decision"] for e in history.snapshot(project)["changes"]} == {"kept", "rejected"}
    saved = project.cut_file("main").read_bytes()
    monkeypatch.setenv("PATH", str(tmp_path))
    stub = tmp_path / "codex"
    stub.write_text("""#!/bin/sh
/bin/cat > "$PACKET"
printf '%s' '{"note":"Longer holds.","proposal":{"text":"Hold longer","context":"Opener","reason":"Two revisions","batches":["b1","b2"]}}'
""")
    stub.chmod(0o700)
    packet = tmp_path / "packet"
    monkeypatch.setenv("PACKET", str(packet))
    def brief():
        return json.loads(creative_context.brief(project).split("] ", 1)[1])
    assert brief()["history"]["pending"]
    assert reflection.run(project, "codex", enabled=True)["proposed"]
    assert "PRIVATE" not in packet.read_text() and "unused.mov" not in packet.read_text()
    assert project.cut_file("main").read_bytes() == saved
    pending, = taste.handle(project, {})["items"]
    assert pending["status"] == "pending" and "explicitly kept" in pending["evidence_summary"][0]
    result = brief()
    assert not result["history"]["pending"] and result["history"]["reflection"]
    assert result["confirmed"]["total"] == 0 and "Hold longer" not in str(result)
    taste.handle(project, dict(action="confirm", id=pending["id"], revision=pending["revision"]))
    assert "Hold longer" in str(brief()["confirmed"])


def test_notebook_reports_review_without_a_proposal(project, monkeypatch):
    from localcut import app_api
    change(project)
    def page():
        return app_api._dispatch("taste", {"edit_dir": str(project.edit)}).get("review")
    assert page() is None
    monkeypatch.setattr(reflection, "_invoke", lambda *_: dict(note="", proposal=None))
    reflection.run(project, "codex", enabled=True)
    report = page()
    assert report["state"] == "current" and report["completed"] > 0
    assert report["agent"] == "codex" and report["proposed"] is False and not report["note"]
    assert len(report["evidence"]["comparisons"]) == 1
    assert report["names"][report["evidence"]["changes"][0]["cut"]] == "secret"
    path = project.app_state / "reflection.json"
    assert "PRIVATE" not in path.read_text() and "secret" not in path.read_text()
    feedback.clear(project, "secret")
    assert page()["state"] == "older" and "evidence" not in page()
    feedback.set_enabled(project, False)
    assert page() is None


def test_notebook_legacy_and_unreadable(project):
    project.app_state.mkdir(parents=True, exist_ok=True)
    path = project.app_state / "reflection.json"
    path.write_text(json.dumps(dict(note="Previous result", fingerprint=history.snapshot(project)["fingerprint"])))
    assert reflection.notebook(project) == {"note": "Previous result", "state": "current"}
    path.write_text("invalid")
    assert reflection.notebook(project)["state"] == "unavailable"
    assert reflection.current(project, "bad") is None
