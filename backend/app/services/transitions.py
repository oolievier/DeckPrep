from __future__ import annotations

from typing import Any
from .setlist import transition_score


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _fmt_time(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    m = seconds // 60
    s = seconds % 60
    return f"{m:02d}:{s:02d}"


def _beats(track: dict[str, Any]) -> list[float]:
    beats = track.get("beats") or []
    try:
        return sorted(float(b) for b in beats if b is not None)
    except Exception:
        return []


def _snap_beat(t: float, beats: list[float]) -> float:
    """Snap a time to the nearest detected beat."""
    if not beats:
        return round(t, 2)
    return round(min(beats, key=lambda b: abs(b - t)), 3)


def _snap_bar(t: float, beats: list[float]) -> float:
    """Snap a time to the nearest detected downbeat (beat 1 of a 4-beat bar)."""
    if len(beats) < 4:
        return _snap_beat(t, beats)
    downbeats = [b for i, b in enumerate(beats) if i % 4 == 0]
    if not downbeats:
        return _snap_beat(t, beats)
    return round(min(downbeats, key=lambda b: abs(b - t)), 3)


def _beat_interval(track: dict[str, Any]) -> float:
    beats = _beats(track)
    if len(beats) >= 3:
        diffs = [beats[i + 1] - beats[i] for i in range(len(beats) - 1)]
        diffs = [d for d in diffs if 0.15 < d < 2.0]
        if diffs:
            diffs.sort()
            return float(diffs[len(diffs) // 2])
    bpm = float(track.get("bpm") or 120)
    return 60.0 / max(bpm, 1.0)


def tempo_lock(track_a: dict[str, Any], track_b: dict[str, Any]) -> dict[str, Any]:
    """Compute the tempo adjustment needed so B's beatgrid matches A's exactly."""
    ia = _beat_interval(track_a)
    ib = _beat_interval(track_b)
    rate = ib / ia  # playing B at `rate` speed makes its interval equal A's
    # normalize half/double-time grids so the pitch fader stays near 0%
    candidates = [rate, rate / 2.0, rate * 2.0]
    rate = min(candidates, key=lambda r: abs(r - 1.0))
    # Derive BPM from the beatgrid when available: older analyses stored a
    # doubled BPM while keeping a half-time grid, which would mislead the user.
    bpm_a = 60.0 / ia if _beats(track_a) else float(track_a.get("bpm") or 120.0)
    bpm_b = 60.0 / ib if _beats(track_b) else float(track_b.get("bpm") or 120.0)
    return {
        "source_bpm": round(bpm_b, 2),
        "target_bpm": round(bpm_a, 2),
        "rate": round(float(rate), 5),
        "pitch_percent": round((rate - 1.0) * 100.0, 2),
        "beat_interval_a": round(ia, 4),
        "beat_interval_b": round(ib, 4),
    }


def pick_mix_points(track_a: dict[str, Any], track_b: dict[str, Any]) -> dict[str, Any]:
    dur_a = float(track_a.get("duration") or 0)
    dur_b = float(track_b.get("duration") or 0)
    cues_a = {c.get("kind") or c.get("name"): c for c in track_a.get("cues", [])}
    cues_b = {c.get("kind") or c.get("name"): c for c in track_b.get("cues", [])}

    # prefer explicit cue kinds
    mix_out = None
    mix_in = None
    for k in ["mix_out", "Mix Out (outro start)"]:
        if k in cues_a:
            mix_out = float(cues_a[k]["time"])
            break
    for k in ["mix_in", "Mix In (end intro)"]:
        if k in cues_b:
            mix_in = float(cues_b[k]["time"])
            break

    # fallback to segments
    segs_a = track_a.get("segments") or []
    segs_b = track_b.get("segments") or []
    if mix_out is None:
        outro = next((s for s in segs_a if str(s.get("name", "")).lower().startswith("outro")), None)
        mix_out = float(outro["start"]) if outro else dur_a * 0.78
    if mix_in is None:
        intro = next((s for s in segs_b if str(s.get("name", "")).lower().startswith("intro")), None)
        mix_in = float(intro["end"]) if intro else min(16.0, dur_b * 0.2)

    beats_a, beats_b = _beats(track_a), _beats(track_b)
    mix_out = _clamp(mix_out, 0, max(0, dur_a - 5))
    mix_in = _clamp(mix_in, 0, max(0, dur_b - 5))
    raw_mix_out, raw_mix_in = mix_out, mix_in
    # downbeats: everything below is derived from these, so the grids overlap
    mix_out = _snap_bar(mix_out, beats_a)
    mix_in = _snap_bar(mix_in, beats_b)

    tempo = tempo_lock(track_a, track_b)
    rate = max(0.5, min(2.0, float(tempo["rate"])))

    # suggest an 8-16 bar blend window on A's grid
    bar_sec_a = 4.0 * float(tempo["beat_interval_a"])
    blend_bars = 16 if abs(float(tempo["source_bpm"]) - float(tempo["target_bpm"])) <= 4 else 8
    blend_seconds = blend_bars * bar_sec_a

    pre_seconds = 4 * bar_sec_a
    a_start = _snap_bar(max(0.0, mix_out - pre_seconds), beats_a)
    a_end = _snap_bar(min(dur_a, mix_out + blend_seconds + 2 * bar_sec_a), beats_a)
    # B is time-stretched to A's tempo: pre-roll in B's original time = pre_seconds * rate
    b_start = _snap_beat(max(0.0, mix_in - pre_seconds * rate), beats_b)
    b_end = _snap_beat(min(dur_b, b_start + (a_end - a_start) * rate), beats_b)

    # how far the detected phrase cues had to move to land on a downbeat (ms)
    phase_error_ms = round(
        max(abs(mix_out - raw_mix_out), abs(mix_in - raw_mix_in)) * 1000.0, 1
    )

    return {
        "a_mix_out": round(mix_out, 3),
        "b_mix_in": round(mix_in, 3),
        "a_window_start": round(a_start, 3),
        "a_window_end": round(a_end, 3),
        "b_window_start": round(b_start, 3),
        "b_window_end": round(b_end, 3),
        "blend_bars": blend_bars,
        "beat_aligned": len(beats_a) >= 4 and len(beats_b) >= 4,
        "phase_error_ms": phase_error_ms,
    }


def choose_technique(score: dict[str, Any], track_a: dict[str, Any], track_b: dict[str, Any]) -> str:
    s = score["score"]
    energy_a = float(track_a.get("energy") or 0)
    energy_b = float(track_b.get("energy") or 0)
    bpm_diff = abs(float(track_a.get("bpm") or 0) - float(track_b.get("bpm") or 0))
    if s >= 0.8 and bpm_diff <= 4:
        return "Long blend (bass swap)"
    if s >= 0.65:
        return "Phrase-aligned blend"
    if energy_b - energy_a > 0.2:
        return "Cut on drop / quick swap"
    if bpm_diff > 8:
        return "Echo/fade out then drop in"
    return "Filter blend / quick transition"


def build_transition_plan(track_a: dict[str, Any], track_b: dict[str, Any]) -> dict[str, Any]:
    score = transition_score(track_a, track_b)
    pts = pick_mix_points(track_a, track_b)
    technique = choose_technique(score, track_a, track_b)

    tempo = tempo_lock(track_a, track_b)
    bar_a = 4.0 * float(tempo["beat_interval_a"])
    warnings: list[str] = []

    # beginner-friendly step plan
    steps = [
        {
            "at": "A " + _fmt_time(pts["a_window_start"]),
            "action": f"Deck A is playing. Find the outro/phrase near {_fmt_time(pts['a_mix_out'])}. Let it play.",
            "detail": "Listen for a clean phrase (8/16 bars). This is where you prepare the mix out.",
        },
        {
            "at": "A " + _fmt_time(max(0, pts['a_mix_out'] - bar_a * 8)),
            "action": "Cue Deck B at its intro/mix-in point and get ready.",
            "detail": f"Set Deck B to around {_fmt_time(pts['b_mix_in'])}. Match the beat/phrase start (count 1-2-3-4).",
        },
        {
            "at": "A " + _fmt_time(pts["a_mix_out"]),
            "action": "Start Deck B on the downbeat (beat 1 of a phrase).",
            "detail": f"Match tempo to {tempo['target_bpm']:.1f} BPM ({tempo['pitch_percent']:+.1f}% pitch) and release cue so both kicks land together. Cue snap: {pts['phase_error_ms']:.0f} ms; the audio preview fine-tunes the grid.",
        },
        {
            "at": "A +" + str(4) + " bars",
            "action": "Bring crossfader to the middle and raise Deck B fader.",
            "detail": "Both tracks are audible. Keep Deck B bass LOW for now to avoid mud.",
        },
        {
            "at": "A +" + str(8) + " bars",
            "action": "Do the bass swap: lower Deck A LOW EQ/bass, raise Deck B LOW EQ/bass.",
            "detail": "This is the key move. Swap the bass smoothly over 4-8 beats so the groove stays clean.",
        },
        {
            "at": "A +" + str(16) + " bars",
            "action": "Move crossfader toward Deck B and fade Deck A out.",
            "detail": f"Once Deck B is stable, take Deck A out. Transition complete around B {_fmt_time(pts['b_window_end'])}.",
        },
    ]

    if abs(float(tempo["pitch_percent"])) > 6:
        warnings.append(f"Large tempo shift ({tempo['pitch_percent']:+.1f}%). Beat-matching will sound stretched; consider a different order.")
    if not pts.get("beat_aligned"):
        warnings.append("Beat grid is incomplete for one track; mix points could not be locked to a bar.")

    if score["bpm"] < 0.6:
        warnings.append("BPM match is weak. Adjust tempo or choose a shorter/echo transition.")
    if score["key"] < 0.5:
        warnings.append("Keys may clash. Try a different track order or mix during a drum-only section.")
    if abs(float(track_a.get("energy") or 0) - float(track_b.get("energy") or 0)) > 0.35:
        warnings.append("Large energy jump. Use a filter sweep or a quick cut to make it intentional.")

    # timeline for animation (seconds relative to transition start)
    timeline = [
        {"t": 0.0, "action": "play_a", "label": "Deck A playing"},
        {"t": 2.0, "action": "cue_b", "label": "Cue Deck B"},
        {"t": 4.0, "action": "start_b", "label": "Start Deck B (downbeat)"},
        {"t": 6.0, "action": "cross_middle", "label": "Crossfader to middle"},
        {"t": 8.0, "action": "bass_swap", "label": "Bass swap"},
        {"t": 12.0, "action": "to_b", "label": "Fade to Deck B"},
        {"t": 14.0, "action": "done", "label": "Transition complete"},
    ]

    return {
        "from_track": {"id": track_a.get("id"), "title": track_a.get("title"), "artist": track_a.get("artist"), "bpm": track_a.get("bpm"), "camelot": track_a.get("camelot")},
        "to_track": {"id": track_b.get("id"), "title": track_b.get("title"), "artist": track_b.get("artist"), "bpm": track_b.get("bpm"), "camelot": track_b.get("camelot")},
        "score": score,
        "technique": technique,
        "points": pts,
        "beat_alignment": tempo,
        "steps": steps,
        "warnings": warnings,
        "timeline": timeline,
        "text_summary": f"Mix out A at {_fmt_time(pts['a_mix_out'])} into B at {_fmt_time(pts['b_mix_in'])} using {technique}.",
    }
