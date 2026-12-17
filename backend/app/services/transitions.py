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

    mix_out = _clamp(mix_out, 0, max(0, dur_a - 5))
    mix_in = _clamp(mix_in, 0, max(0, dur_b - 5))

    # suggest an 8-16 bar blend window (approx using bpm)
    bpm_a = float(track_a.get("bpm") or 120)
    bpm_b = float(track_b.get("bpm") or 120)
    bar_sec_a = 60.0 / max(bpm_a, 1) * 4
    bar_sec_b = 60.0 / max(bpm_b, 1) * 4
    blend_bars = 16 if abs(bpm_a - bpm_b) <= 4 else 8
    blend_seconds = blend_bars * bar_sec_a

    a_start = _clamp(mix_out - bar_sec_a * 4, 0, max(0, dur_a - 10))
    a_end = _clamp(mix_out + bar_sec_a * 8, a_start + 5, dur_a)
    b_start = _clamp(max(0, mix_in - bar_sec_b * 4), 0, max(0, dur_b - 10))
    b_end = _clamp(b_start + blend_seconds, b_start + 5, dur_b)

    return {
        "a_mix_out": round(mix_out, 2),
        "b_mix_in": round(mix_in, 2),
        "a_window_start": round(a_start, 2),
        "a_window_end": round(a_end, 2),
        "b_window_start": round(b_start, 2),
        "b_window_end": round(b_end, 2),
        "blend_bars": blend_bars,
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

    bpm_a = float(track_a.get("bpm") or 120)
    bpm_b = float(track_b.get("bpm") or 120)
    bar_a = 60.0 / max(bpm_a, 1) * 4
    bar_b = 60.0 / max(bpm_b, 1) * 4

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
            "detail": "Press play/cue release so Deck B's kick lands together with Deck A's kick.",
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

    warnings = []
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
        "steps": steps,
        "warnings": warnings,
        "timeline": timeline,
        "text_summary": f"Mix out A at {_fmt_time(pts['a_mix_out'])} into B at {_fmt_time(pts['b_mix_in'])} using {technique}.",
    }
