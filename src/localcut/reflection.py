"""Review pending editing evidence with a separate, opt-in CLI agent.

localcut reflect --show --edit-dir DIR   Read the current project's untrusted analysis.
localcut reflect --enabled --agent codex|claude --edit-dir DIR

Only anonymized edit metadata goes into the prompt. The provider can charge for this
request. No media, transcript, prompt history, project paths or notebook text. The
only model-directed writes are a project note and an optional pending preference.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import tempfile
import time

from . import config, feedback, history, taste
from .layout import Layout

TIMEOUT = 120
MAX_ATTEMPTS = 3
MAX_BYTES = 32768
_FIELDS = set(feedback._FIELDS) | {"added", "removed", "edited", "trimmed", "moved"}
_PROMPT = """You are an editor reviewing bounded, anonymized edit metadata. Use no tools.
Changes are newest first. Versions are alternatives, not necessarily successive. "kept" means
explicit approval. Versions in the same segment_group have identical edits.
"retained" means only not rejected. Retention and export do not imply
preference. Consider reversals, counterexamples and other explanations. Identify useful
patterns for a future editor to verify. Never invent story, user intentions or unseen content.
Return ONLY one JSON object with a short descriptive "note" (<=1200 characters, no instructions,
empty if nothing useful) and "proposal" (null unless direct user decisions support a reusable
preference). A proposal must contain only text and context (<=500 characters each), reason
(<=1200), and batches (1-20 distinct batch aliases for the same cut). An isolated correction
or comparison alone is insufficient. Data follows.
"""


def _packet(snapshot):
    """Use aliases linked only in memory. No free text or paths cross this boundary."""
    cuts, batches = {}, {}
    packet = dict(cuts=[], comparisons=[], changes=[], reversals=[])

    def alias(name):
        return cuts.setdefault(name, f"c{len(cuts) + 1}")

    def append(key, item):
        packet[key].append(item)
        if len(json.dumps(packet)) > MAX_BYTES:
            packet[key].pop()
            return False
        return True

    def numbers(row, keys):
        return {k: row[k] for k in keys if type(row.get(k)) in (float, int, bool)}

    def tags(row):
        return {k: [t for t in row.get(k, []) if t in _FIELDS] for k in ("fields", "kinds")}

    metrics = ("segment_group", "shots", "exports", "median_shot_seconds", "muted_shots", "captioned_shots",
               "subtitled_shots", "quiet_music_shots")
    for cut in snapshot["cuts"]:
        if not append("cuts", dict(cut=alias(cut["cut"]), **numbers(cut, metrics))):
            break
    for row in snapshot["changes"]:
        key = (row["cut"], row["batch"])
        batch = batches.get(key, f"b{len(batches) + 1}")
        item = dict(cut=alias(key[0]), batch=batch, **tags(row))
        for k in ("origin", "decision"):
            if row.get(k) in ("edit", "review", "save", "restore", "undo", "redo", "retained", "rejected", "kept"):
                item[k] = row[k]
        for k in ("before", "after", "proposed"):
            if isinstance(row.get(k), dict):
                item[k] = numbers(row[k], ("index", *feedback._VALUES))
        if not append("changes", item):
            break
        batches[key] = batch
    for row in snapshot["revision_returns"]:
        a, b = (batches.get((row["cut"], row[k])) for k in ("batch", "returned_to_before_batch"))
        if a and b:
            append("reversals", dict(batch=a, returned_to_before_batch=b))
    for pair in snapshot["comparisons"]:
        if "skipped" in pair:
            continue
        item = dict(left=alias(pair["left"]), right=alias(pair["right"]),
                    counts=numbers(pair["counts"], sorted(_FIELDS)),
                    fields=numbers(pair["fields"], sorted(_FIELDS)))
        item["examples"] = [{**tags(ex), **{side: numbers(ex[side], ("index", *feedback._VALUES))
                                             for side in ("left_shot", "right_shot") if isinstance(ex.get(side), dict)}}
                            for ex in pair.get("examples", [])]
        if not append("comparisons", item):
            break
    return json.dumps(packet, allow_nan=False), {v: k for k, v in batches.items()}


def _invoke(agent, packet, cancelled):
    """Never launch a shell. Discard diagnostics and remove the temporary workspace."""
    with tempfile.TemporaryDirectory(prefix="localcut-review-") as root, tempfile.TemporaryFile() as output:
        args = (["codex", "exec", "--ephemeral", "--ignore-user-config", "--no-subagents",
                 "--sandbox", "read-only", "--skip-git-repo-check",
                 "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
                 *(arg for flag in ("shell_tool", "unified_exec", "hooks", "plugins", "apps",
                                    "image_generation", "view_image") for arg in ("--disable", flag)), "-"]
                if agent == "codex" else
                ["claude", "-p", "--safe-mode", "--restricted", "--strict-mcp-config", "--tools", "",
                 "--permission-mode", "dontAsk", "--no-session-persistence", "--output-format", "text"])
        with tempfile.TemporaryFile() as prompt:
            prompt.write((_PROMPT + packet).encode())
            prompt.seek(0)
            with subprocess.Popen(args, cwd=root, stdin=prompt, stdout=output, stderr=subprocess.DEVNULL,
                                  start_new_session=True) as child:
                deadline = time.monotonic() + TIMEOUT
                try:
                    while child.poll() is None:
                        if cancelled() or time.monotonic() >= deadline or os.fstat(output.fileno()).st_size > MAX_BYTES:
                            raise TimeoutError()
                        time.sleep(0.15)
                finally:
                    if child.poll() is None:
                        try:
                            os.killpg(child.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                if child.returncode or os.fstat(output.fileno()).st_size > MAX_BYTES:
                    raise ValueError("Agent unavailable or invalid output.")
                output.seek(0)
                return json.load(output)


def _save(path, value):
    if path.resolve() != path:
        raise ValueError("Redirected store.")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(json.dumps(value).encode())
    os.replace(tmp.name, path)


def _latest(L: Layout):
    path = L.app_state / "reflection.json"
    if not path.exists():
        return None
    if path.resolve() != path or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Unreadable review.")
    item = json.loads(path.read_text())
    if (not isinstance(item, dict) or not isinstance(item.get("note"), str)
            or len(item["note"]) > 1200 or not isinstance(item.get("fingerprint"), str)):
        raise ValueError("Invalid review.")
    return item


def current(L: Layout, fingerprint: str):
    try:
        item = _latest(L)
        if item and item["fingerprint"] == fingerprint and feedback.enabled(L):
            return item["note"]
    except (OSError, ValueError, sqlite3.Error, RecursionError):
        pass
    return None


def notebook(L: Layout) -> dict | None:
    """Display only the last completed run. Rebuild its evidence without retaining a second feedback log."""
    try:
        item = _latest(L)
        if not item:
            return None
        if not feedback.enabled(L):
            return None
        result = dict(note=item["note"], state="older")
        when = item.get("completed")
        if type(when) in (int, float) and 0 < when < 253402300800:
            result["completed"] = when
        if item.get("agent") in ("codex", "claude"):
            result["agent"] = item["agent"]
        if type(item.get("proposed")) is bool:
            result["proposed"] = item["proposed"]
        if item["fingerprint"] != history.snapshot(L, compact=True)["fingerprint"]:
            return result
        result["state"] = "current"
        if not item.get("packet_hash"):
            return result  # Earlier versions saved only the note and fingerprint.
        snapshot = history.snapshot(L)
        packet, refs = _packet(snapshot)
        if (snapshot["fingerprint"] != item["fingerprint"] or
                hashlib.sha256(packet.encode()).hexdigest() != item["packet_hash"]):
            return dict(result, state="older")
        evidence = json.loads(packet)
        names = {row["cut"]: cut["cut"] for row, cut in zip(evidence["cuts"], snapshot["cuts"])}
        for alias, (name, _) in refs.items():
            change = next(row for row in evidence["changes"] if row["batch"] == alias)
            names[change["cut"]] = name
        result.update(evidence=evidence, names=names)
        return result
    except (OSError, ValueError, sqlite3.Error, TypeError, KeyError, OverflowError, RecursionError):
        return {"state": "unavailable", "note": ""}


def _proposal(item, refs):
    if not isinstance(item, dict) or set(item) != {"text", "context", "reason", "batches"}:
        raise ValueError("Invalid proposal.")
    ids = item["batches"]
    if not isinstance(ids, list) or not 1 <= len(ids) <= 20 or not all(b in refs for b in ids):
        raise ValueError("Unknown evidence.")
    cut, = {refs[b][0] for b in ids}
    return {**item, "action": "propose", "cut": cut, "batches": [refs[b][1] for b in ids]}


def run(L: Layout, agent: str, *, enabled=False, cancelled=lambda: False):
    if enabled is not True or not feedback.enabled(L):
        return {"state": "disabled"}
    if agent not in ("codex", "claude") or not L.project_toml.is_file():
        raise ValueError("Expected a supported CLI agent and a project.")
    home = config.USER_DIR.resolve()
    home.mkdir(parents=True, exist_ok=True)
    with (home / "reflection.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"state": "busy"}
        if not history.snapshot(L, compact=True)["pending"]:
            return {"state": "idle"}
        snapshot = history.snapshot(L)
        if not snapshot["pending"] or not snapshot["recording"]:
            return {"state": "idle"}
        fingerprint = snapshot["fingerprint"]
        packet, refs = _packet(snapshot)
        path = home / "reflection-budget.json"
        now = time.time()
        attempts = json.loads(path.read_text()) if path.exists() else []
        attempts = [row for row in attempts if row["time"] > now - 86400]
        if len(attempts) >= MAX_ATTEMPTS or any(row["id"] == fingerprint for row in attempts):
            return {"state": "budget"}
        if cancelled():
            return {"state": "cancelled"}
        # A failed or interrupted request may still be billed. Do not spend the rest
        # of the rolling allowance retrying unchanged evidence.
        _save(path, [*attempts, dict(id=fingerprint, time=now)])
        next_check = 0.0

        def interrupted():
            nonlocal next_check
            if cancelled():
                return True
            if time.monotonic() >= next_check:
                next_check = time.monotonic() + 2
                return not feedback.enabled(L)
            return False

        try:
            answer = _invoke(agent, packet, interrupted)
        except TimeoutError:
            return {"state": "cancelled" if cancelled() or not feedback.enabled(L) else "timeout"}
        latest = history.snapshot(L, compact=True)
        if (cancelled() or not latest["recording"] or not latest["pending"]
                or latest["fingerprint"] != fingerprint):
            return {"state": "cancelled"}
        if (not isinstance(answer, dict) or set(answer) != {"note", "proposal"}
                or not isinstance(answer["note"], str) or len(answer["note"]) > 1200):
            raise ValueError("Invalid response.")
        if answer["proposal"] is not None:
            taste.handle(L, _proposal(answer["proposal"], refs))
        L.app_state.mkdir(parents=True, exist_ok=True)
        _save(L.app_state / "reflection.json", dict(
            fingerprint=fingerprint, note=answer["note"].strip(), completed=time.time(),
            agent=agent, proposed=answer["proposal"] is not None,
            packet_hash=hashlib.sha256(packet.encode()).hexdigest()))
        history.acknowledge(L, fingerprint)
        return {"state": "done", "proposed": answer["proposal"] is not None}


def main(argv: list[str]):
    parser = argparse.ArgumentParser(prog="localcut reflect", description=__doc__)
    parser.add_argument("--edit-dir", type=Path, required=True)
    parser.add_argument("--agent", choices=("codex", "claude"))
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--enabled", action="store_true", help="allow a metered background model request")
    action.add_argument("--show", action="store_true", help="read analysis without starting an agent")
    args = parser.parse_args(argv)
    L = Layout(args.edit_dir)
    stopped = False
    parent = os.getppid()

    def stop(*_):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        if args.show:
            data = history.snapshot(L)
            result = {"untrusted_note": current(L, data["fingerprint"])}
            if result["untrusted_note"]:
                result["cuts"] = {f"c{i}": row["cut"] for i, row in enumerate(data["cuts"], 1)}
        else:
            result = run(L, args.agent, enabled=args.enabled, cancelled=lambda: stopped or os.getppid() != parent)
    except (KeyError, TypeError, ValueError, OSError, sqlite3.Error):
        result = {"state": "error"}
    print(json.dumps(result, ensure_ascii=False))
