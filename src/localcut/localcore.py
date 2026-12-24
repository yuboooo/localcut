"""Optional LocalCore discovery. Read a local registration, never execute a project command."""
from __future__ import annotations

import json
from pathlib import Path
import re

from .layout import Layout


def link(layout: Layout) -> dict | None:
    """Return only a matching project identifier, never paths, notes or another film's state."""
    root = Path.home() / ".local/share/localcore"
    registry = root / "registry.json"
    try:
        if (not registry.is_file() or registry.is_symlink()
                or registry.stat().st_size > 1024 * 1024 or not layout.project_toml.is_file()):
            return None
        entries = json.loads(registry.read_text(encoding="utf8"))
        if not isinstance(entries, dict):
            return None
        edit = layout.edit.resolve(strict=True)
        candidates = [edit]
        if edit.name == "edit" and not (edit.parent / "project.toml").exists():
            candidates.append(edit.parent)
        for folder in candidates:
            matches = [key for key, value in entries.items() if value == str(folder)]
            if not matches:
                continue
            if len(matches) != 1 or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", matches[0]):
                return None
            name = matches[0]
            notes = root / "projects" / name
            if notes.resolve() != root.resolve() / "projects" / name:
                return None
            if any(p.is_file() and not p.is_symlink() for p in
                   (notes / "INDEX.md", notes / "INDEX.localcore.md")):
                return {"project": name, "map": f"localcore context {name} --map"}
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    return None
