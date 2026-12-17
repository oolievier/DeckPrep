from __future__ import annotations

from typing import Any

CAMELOT_ORDER = {
    # map camelot to (number, mode)
    **{f"{n}A": (n, "A") for n in range(1, 13)},
    **{f"{n}B": (n, "B") for n in range(1, 13)},
}


def camelot_distance(a: str | None, b: str | None) -> int:
    if not a or not b or a not in CAMELOT_ORDER or b not in CAMELOT_ORDER:
        return 6
    na, ma = CAMELOT_ORDER[a]
    nb, mb = CAMELOT_ORDER[b]
    # same
    if a == b:
        return 0
    # relative major/minor
    if na == nb and ma != mb:
        return 1
    # adjacent same mode
    if ma == mb:
        diff = min((na - nb) % 12, (nb - na) % 12)
        if diff == 1:
            return 1
        return diff + 1
    # diagonal (one step and mode change) often ok
    diff = min((na - nb) % 12, (nb - na) % 12)
    if diff == 1:
        return 2
    return diff + 2


def bpm_score(a: float | None, b: float | None) -> tuple[float, str]:
    if not a or not b:
        return 0.3, "BPM unknown"
    a = float(a); b = float(b)
    candidates = [(b, "direct"), (b * 2, "double"), (b / 2, "half")]
    best = min(candidates, key=lambda x: abs(a - x[0]))
    diff = abs(a - best[0])
    pct = diff / max(a, 1.0)
    if diff <= 2:
        s = 1.0
    elif diff <= 5:
        s = 0.85
    elif diff <= 8:
        s = 0.65
    elif pct <= 0.06:
        s = 0.6
    else:
        s = max(0.1, 1.0 - pct * 2)
    note = f"{'match' if best[1]=='direct' else best[1]+'-time match'} ({a:.1f} -> {b:.1f} BPM, diff {diff:.1f})"
    return s, note


def transition_score(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    bs, bnote = bpm_score(a.get("bpm"), b.get("bpm"))
    cd = camelot_distance(a.get("camelot"), b.get("camelot"))
    ks = {0: 1.0, 1: 0.95, 2: 0.8, 3: 0.6, 4: 0.45}.get(cd, 0.25)
    ea = float(a.get("energy") or 0.0)
    eb = float(b.get("energy") or 0.0)
    ediff = abs(ea - eb)
    es = max(0.2, 1.0 - ediff * 1.5)
    total = bs * 0.45 + ks * 0.4 + es * 0.15
    reasons = []
    reasons.append(bnote)
    if a.get("camelot") and b.get("camelot"):
        reasons.append(f"Camelot {a.get('camelot')} -> {b.get('camelot')}")
    reasons.append(f"Energy {ea:.2f} -> {eb:.2f}")
    label = "great" if total >= 0.8 else "ok" if total >= 0.6 else "risky"
    return {"score": round(total, 3), "label": label, "reasons": reasons, "bpm": round(bs, 3), "key": round(ks, 3), "energy": round(es, 3)}


def generate_auto_setlist(tracks: list[dict[str, Any]], mode: str = "warmup_peak_cooldown") -> list[int]:
    # Greedy ordering: start with lower energy then build; choose next by transition score with energy target
    remaining = [t for t in tracks if t.get("analysis_status") == "done" or t.get("bpm")]
    remaining = remaining or tracks[:]
    if not remaining:
        return []
    # annotate
    for t in remaining:
        t.setdefault("energy", 0.0)
        t.setdefault("bpm", 0.0)

    # choose start: lower energy, moderate bpm
    def start_key(t):
        return (float(t.get("energy") or 0.0), float(t.get("bpm") or 0.0))
    ordered = [min(remaining, key=start_key)]
    remaining = [t for t in remaining if t["id"] != ordered[0]["id"]]

    n = 1 + len(remaining)
    for idx in range(1, n):
        progress = idx / max(1, n - 1)
        # target energy curve
        if mode == "steady":
            target = 0.65
        elif mode == "peak_only":
            target = 0.3 + 0.7 * progress
        else:  # warmup_peak_cooldown
            if progress < 0.6:
                target = 0.35 + 0.65 * (progress / 0.6)
            else:
                target = 1.0 - 0.5 * ((progress - 0.6) / 0.4)
        prev = ordered[-1]
        best = None
        best_val = -1e9
        for cand in remaining:
            ts = transition_score(prev, cand)["score"]
            e = float(cand.get("energy") or 0.0)
            energy_fit = 1.0 - min(1.0, abs(e - target))
            val = ts * 0.75 + energy_fit * 0.25
            if val > best_val:
                best_val = val
                best = cand
        if best is None:
            break
        ordered.append(best)
        remaining = [t for t in remaining if t["id"] != best["id"]]

    return [int(t["id"]) for t in ordered]


def _target_energy(mode: str, progress: float) -> float:
    if mode == "steady":
        return 0.65
    if mode == "peak_only":
        return 0.3 + 0.7 * progress
    if mode == "cooldown_only":
        return 1.0 - 0.6 * progress
    if progress < 0.6:
        return 0.35 + 0.65 * (progress / 0.6)
    return 1.0 - 0.5 * ((progress - 0.6) / 0.4)


def _fitness(order: list[int], track_by_id: dict[int, dict[str, Any]], mode: str) -> float:
    if not order:
        return 0.0
    n = len(order)
    trans = 0.0
    for i in range(n - 1):
        trans += transition_score(track_by_id[order[i]], track_by_id[order[i + 1]])["score"]
    trans = trans / max(1, n - 1)

    # energy curve fit
    fits = []
    for i, tid in enumerate(order):
        progress = i / max(1, n - 1)
        target = _target_energy(mode, progress)
        e = float(track_by_id[tid].get("energy") or 0.0)
        fits.append(1.0 - min(1.0, abs(e - target)))
    curve = sum(fits) / n

    # smoothness penalty for bpm jumps (extra emphasis)
    smooth = 0.0
    for i in range(n - 1):
        a = float(track_by_id[order[i]].get("bpm") or 0)
        b = float(track_by_id[order[i + 1]].get("bpm") or 0)
        if a and b:
            diff = min(abs(a - b), abs(a - b * 2), abs(a * 2 - b))
            smooth += max(0.0, 1.0 - diff / 25.0)
    smooth = smooth / max(1, n - 1)

    return trans * 0.55 + curve * 0.3 + smooth * 0.15


def find_perfect_order(
    tracks: list[dict[str, Any]],
    mode: str = "warmup_peak_cooldown",
    locked: list[int] | None = None,
    beam_width: int = 120,
) -> dict[str, Any]:
    """Find the best ordering using beam search + 2-opt local polish.

    For small sets (<=9) this explores broadly, otherwise a beam keeps it fast.
    Locks keep specified track IDs in their current relative positions.
    """
    tracks = [t for t in tracks if t.get("analysis_status") == "done" or t.get("bpm")]
    if not tracks:
        return {"track_ids": [], "score": 0.0, "evaluated": 0}
    track_by_id = {int(t["id"]): t for t in tracks}
    all_ids = list(track_by_id.keys())
    n = len(all_ids)
    locked = [int(x) for x in (locked or []) if int(x) in track_by_id]

    # locked anchors: keep locked tracks at their original indices
    anchors = {}
    current_ids = [int(t["id"]) for t in tracks]
    for tid in locked:
        anchors[current_ids.index(tid)] = tid

    free_positions = [i for i in range(n) if i not in anchors]
    free_ids = [tid for tid in all_ids if tid not in locked]

    # beam over free tracks, scoring partial transitions only
    beams: list[tuple[float, list[int]]] = [(0.0, [])]
    for _ in free_ids:
        candidates: list[tuple[float, list[int]]] = []
        for score_so_far, seq in beams:
            for tid in free_ids:
                if tid in seq:
                    continue
                add = 0.0
                if seq:
                    add = transition_score(track_by_id[seq[-1]], track_by_id[tid])["score"]
                candidates.append((score_so_far + add, seq + [tid]))
        candidates.sort(key=lambda x: x[0], reverse=True)
        beams = candidates[: max(10, beam_width)]

    # assemble full orders from beams and polish with 2-opt on free positions
    best_order = None
    best_score = -1.0
    evaluated = 0
    for _, seq in beams:
        order = []
        fi = 0
        for pos in range(n):
            if pos in anchors:
                order.append(anchors[pos])
            else:
                order.append(seq[fi]); fi += 1
        if len(order) != n or len(set(order)) != n:
            continue
        for _ in range(60):
            improved = False
            for i in free_positions:
                for j in free_positions:
                    if i >= j:
                        continue
                    alt = order[:]
                    alt[i], alt[j] = alt[j], alt[i]
                    s = _fitness(alt, track_by_id, mode)
                    evaluated += 1
                    if s > best_score:
                        best_score = s
                        best_order = alt
                        improved = True
            if not improved:
                break
        s = _fitness(order, track_by_id, mode)
        evaluated += 1
        if s > best_score:
            best_score = s
            best_order = order

    # fallback greedy
    if best_order is None:
        best_order = generate_auto_setlist(tracks, mode=mode)
        best_score = _fitness(best_order, track_by_id, mode)

    return {
        "track_ids": [int(x) for x in best_order],
        "score": round(float(best_score), 4),
        "evaluated": evaluated,
        "mode": mode,
        "locked": locked,
    }
