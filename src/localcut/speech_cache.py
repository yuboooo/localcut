"""Inspect local Qwen snapshots without downloading files or loading tensors."""
from __future__ import annotations

import json
import re
from pathlib import Path


def _snapshot(repo: str) -> Path | None:
    from huggingface_hub.constants import HF_HUB_CACHE
    from huggingface_hub.utils import validate_repo_id

    path = Path(repo).expanduser()
    if path.is_dir() or path.is_absolute() or repo.startswith("."):
        return path if path.is_dir() else None
    validate_repo_id(repo)
    root = Path(HF_HUB_CACHE) / ("models--" + repo.replace("/", "--"))
    if not root.exists():
        return None
    # Use the same revision as an offline snapshot_download(repo_id=repo).
    revision = (root / "refs/main").read_text().strip()
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Invalid cached revision")
    return root / "snapshots" / revision


def _tensors(path: Path) -> set[str]:
    """Read only the bounded safetensors header. Detect truncation and holes."""
    with path.open("rb") as f:
        size = int.from_bytes(f.read(8), "little")
        if not 0 < size <= 16 * 1024 * 1024:
            raise ValueError("Invalid tensor header")
        header = json.loads(f.read(size))
    header.pop("__metadata__", None)
    end = 0
    for start, stop in sorted(t["data_offsets"] for t in header.values()):
        if start != end or stop < start:
            raise ValueError("Invalid tensor offsets")
        end = stop
    if not end or path.stat().st_size != 8 + size + end:
        raise ValueError("Incomplete tensor file")
    return set(header)


def model_status(repo: str) -> str:
    """Return ready, missing, incomplete or unknown for one speech model."""
    try:
        root = _snapshot(repo)
        if root is None:
            return "missing"
        for name in ("config.json", "vocab.json", "tokenizer_config.json"):
            obj = json.loads((root / name).read_text())
            if not isinstance(obj, dict) or not obj:
                return "incomplete"
        if not (root / "merges.txt").read_text().strip():
            return "incomplete"
        index = root / "model.safetensors.index.json"
        files = {p.name: p for p in root.glob("*.safetensors")}
        if index.exists() or index.is_symlink():
            weights = json.loads(index.read_text())["weight_map"]
            if not weights or set(weights.values()) != set(files):
                return "incomplete"
            for name, path in files.items():
                if _tensors(path) != {k for k, v in weights.items() if v == name}:
                    return "incomplete"
        elif set(files) == {"model.safetensors"}:
            _tensors(files["model.safetensors"])
        else:
            return "incomplete"
        return "ready"
    except (ImportError, PermissionError):
        return "unknown"
    except (FileNotFoundError, ValueError, TypeError, AttributeError, KeyError):
        return "incomplete"
    except OSError:
        return "unknown"
