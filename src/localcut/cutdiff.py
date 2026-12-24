"""Compare two cut lists and resolve a review — the "diff" behind accept / reject per change.

    changes = diff(base, new)               # what changed between the accepted cut list and a new one
    result  = resolve(base, new, rejected)  # the new list with the rejected changes undone

Segments are matched by source and overlapping source range, so a trimmed shot is "the same shot, trimmed",
not "one removed, one added". One change per segment; a segment can be e.g. moved *and* trimmed.
"""

from __future__ import annotations

from typing import Any

Seg = dict[str, Any]

TIMING = ("in", "out", "speed", "hold", "max_out", "bars", "anchor")


def _overlap(a: Seg, b: Seg) -> float:
    try:
        return min(float(a["out"]), float(b["out"])) - max(float(a["in"]), float(b["in"]))
    except (KeyError, TypeError, ValueError):
        return -1.0


def _match(base: list[Seg], new: list[Seg]) -> dict[int, int]:
    """new index → base index."""
    used: set[int] = set()
    out: dict[int, int] = {}
    # exact copies first, then same source with the largest overlap
    for j, s in enumerate(new):
        for i, b in enumerate(base):
            if i not in used and b == s:
                out[j] = i
                used.add(i)
                break
    for j, s in enumerate(new):
        if j in out:
            continue
        best, best_ov = None, 0.0
        for i, b in enumerate(base):
            if i in used or str(b.get("src")) != str(s.get("src")):
                continue
            ov = _overlap(b, s)
            if ov > best_ov:
                best, best_ov = i, ov
        if best is not None:
            out[j] = best
            used.add(best)
    return out


def _lis(seq: list[int]) -> set[int]:
    """Positions (indices into seq) of one longest increasing subsequence."""
    import bisect
    tails: list[int] = []
    tails_pos: list[int] = []
    prev = [-1] * len(seq)
    for k, v in enumerate(seq):
        p = bisect.bisect_left(tails, v)
        if p == len(tails):
            tails.append(v); tails_pos.append(k)
        else:
            tails[p] = v; tails_pos[p] = k
        prev[k] = tails_pos[p - 1] if p > 0 else -1
    out, k = set(), (tails_pos[-1] if tails_pos else -1)
    while k != -1:
        out.add(k)
        k = prev[k]
    return out


def _dur(s: Seg) -> float:
    try:
        return (float(s["out"]) - float(s["in"])) / float(s.get("speed", 1.0) or 1.0) + float(s.get("hold", 0.0))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _label(s: Seg) -> str:
    return str(s.get("label") or s.get("src") or "shot")


def diff(base: list[Seg], new: list[Seg]) -> list[dict]:
    m = _match(base, new)
    matched_new = sorted(m)                      # new indices that have a base partner, in new order
    stable = _lis([m[j] for j in matched_new])
    moved = {matched_new[k] for k in range(len(matched_new)) if k not in stable}
    changes: list[dict] = []
    for j, s in enumerate(new):
        if j not in m:
            changes.append({"kinds": ["added"], "new_index": j, "base_index": None, "label": _label(s),
                            "detail": f"Added ({_dur(s):.1f} s)"})
            continue
        b = base[m[j]]
        kinds, details = [], []
        if j in moved:
            kinds.append("moved"); details.append(f"Moved (was shot {m[j] + 1})")
        timing = [k for k in TIMING if b.get(k) != s.get(k)]
        if timing:
            kinds.append("trimmed")
            details.append(f"{_dur(b):.1f} s → {_dur(s):.1f} s" if abs(_dur(b) - _dur(s)) > 0.04 else "Timing adjusted")
        rest = [k for k in set(b) | set(s) if k not in TIMING and b.get(k) != s.get(k)]
        if rest:
            kinds.append("edited")
            names = {"subs": "Subtitles", "captions": "Titles", "cutaways": "Cutaways",
                     "overlays": "Graphics", "grade": "Look", "label": "Name",
                     "gain_db": "Volume", "mute": "Sound", "fit": "Framing", "quiet_music": "Music"}
            details.append(", ".join(sorted({names.get(k, k.capitalize()) for k in rest})) + " changed")
        if kinds:
            changes.append({"kinds": kinds, "new_index": j, "base_index": m[j], "label": _label(s),
                            "detail": " · ".join(details)})
    in_new = set(m.values())
    for i, b in enumerate(base):
        if i not in in_new:
            later = [j for j, bi in m.items() if bi > i]          # the first kept shot that came after it
            changes.append({"kinds": ["removed"], "new_index": None, "base_index": i, "label": _label(b),
                            "detail": f"Removed ({_dur(b):.1f} s)", "before_new_index": min(later) if later else None})
    changes.sort(key=lambda c: (c["new_index"] if c["new_index"] is not None else c["base_index"] - 0.5))
    for k, c in enumerate(changes):
        c["id"] = f"c{k + 1}"
    return changes


def resolve(base: list[Seg], new: list[Seg], rejected: set[str] | list[str]) -> list[Seg]:
    """`new` with the rejected changes undone (content restored, moves and removals put back in base order)."""
    rejected = set(rejected)
    changes = diff(base, new)
    m = _match(base, new)
    by_new = {c["new_index"]: c for c in changes if c["new_index"] is not None}
    rows: list[tuple[Seg, int | None]] = []          # (segment, its base index if it has one)
    reinsert: list[int] = []                         # base indices to put back at their base position
    for j, s in enumerate(new):
        c = by_new.get(j)
        if c is None or c["id"] not in rejected:
            rows.append((s, m.get(j)))
            continue
        if "added" in c["kinds"]:
            continue                                 # rejected addition: drop it
        if "moved" in c["kinds"]:
            reinsert.append(m[j])                    # rejected move (with any other edits): back where it was
            continue
        rows.append((base[m[j]], m[j]))              # rejected trim / edit: original content, same place
    reinsert += [c["base_index"] for c in changes if "removed" in c["kinds"] and c["id"] in rejected]
    for i in sorted(reinsert):
        # after the nearest earlier base segment that is in the result, else at the start
        pos = 0
        for k in range(len(rows) - 1, -1, -1):
            bi = rows[k][1]
            if bi is not None and bi < i:
                pos = k + 1
                break
        rows.insert(pos, (base[i], i))
    return [s for s, _ in rows]
