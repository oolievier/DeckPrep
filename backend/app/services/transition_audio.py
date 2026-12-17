from __future__ import annotations

import wave
import warnings
from pathlib import Path
from typing import Any

import numpy as np

from ..db import DATA_DIR
from .transitions import tempo_lock

PREVIEW_DIR = DATA_DIR / "transition_previews"
SR = 22050


def _load_excerpt(path: str, start: float, seconds: float) -> np.ndarray | None:
    import librosa
    try:
        y, _ = librosa.load(
            path, sr=SR, mono=True,
            offset=max(0.0, start), duration=max(0.5, seconds),
        )
    except Exception:
        return None
    if len(y) < SR * 0.25:
        return None
    target = int(seconds * SR)
    if len(y) < target:
        y = np.pad(y, (0, target - len(y)))
    return y[:target].astype(np.float32)


def _tone(freq: float, beat_seconds: float, seconds: float, amp: float = 0.3) -> np.ndarray:
    """Fallback kick/harmonic guide locked to the same beatgrid."""
    t = np.arange(int(seconds * SR)) / SR
    phase = (t % beat_seconds) / beat_seconds
    env = np.exp(-phase * 6.0)
    y = amp * env * (
        np.sin(2 * np.pi * freq * t)
        + 0.4 * np.sin(2 * np.pi * freq * 2 * t)
        + 0.18 * np.sin(2 * np.pi * freq * 3 * t)
    )
    return y.astype(np.float32)


def _key_freq(track: dict[str, Any]) -> float:
    key = str(track.get("camelot") or "8A")
    digits = "".join(ch for ch in key if ch.isdigit()) or "8"
    table = {
        "1": 220.00, "2": 246.94, "3": 261.63, "4": 293.66, "5": 329.63,
        "6": 349.23, "7": 392.00, "8": 261.63, "9": 293.66, "10": 329.63,
        "11": 349.23, "12": 392.00,
    }
    return table.get(digits, 261.63)


def _onset_envelope(y: np.ndarray, hop: int = 128) -> np.ndarray:
    import librosa
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        env = librosa.onset.onset_strength(y=y, sr=SR, hop_length=hop)
    env = np.nan_to_num(np.asarray(env, dtype=float))
    if env.size < 3:
        return env
    std = float(env.std()) or 1.0
    return (env - float(env.mean())) / std


def _refine_phase(a: np.ndarray, b: np.ndarray, beat_seconds: float) -> tuple[np.ndarray, float]:
    """Nudge B by the residual onset offset so transients coincide with A.

    The planning stage already aligns the bar grids; this corrects small
    detection errors (usually a few milliseconds) using onset cross-correlation.
    """
    hop = 128
    oa = _onset_envelope(a, hop)
    ob = _onset_envelope(b, hop)
    if oa.size < 8 or ob.size < 8:
        return b, 0.0

    corr = np.correlate(oa, ob, mode="full")
    # corr index i corresponds to shifting B by (i - len(ob) + 1) frames
    search = max(2, int((beat_seconds * 0.3) * SR / hop))
    center = len(ob) - 1
    lo = max(0, center - search)
    hi = min(len(corr), center + search + 1)
    if hi <= lo:
        return b, 0.0
    lag_frames = int(np.argmax(corr[lo:hi]) + lo) - center
    shift = int(lag_frames * hop)
    if abs(shift) < 2 or abs(shift) > SR * beat_seconds:
        return b, 0.0

    if shift > 0:
        b = np.concatenate((np.zeros(shift, dtype=np.float32), b))[: len(a)]
    else:
        b = np.concatenate((b[-shift:], np.zeros(-shift, dtype=np.float32)))[: len(a)]
    return b, abs(shift) / SR * 1000.0


def _bass_eq(y: np.ndarray, gain: np.ndarray) -> np.ndarray:
    """Sample-varying gentle low-band gain (mimics the LOW EQ swap)."""
    if len(y) < 80:
        return y * gain[: len(y)]
    padded = np.pad(y, (40, 40), mode="edge")
    bass = np.convolve(padded, np.ones(80) / 80, mode="valid")[: len(y)]
    highs = y - bass
    return bass * gain[: len(y)] + highs


def generate_transition_preview(
    track_a: dict[str, Any], track_b: dict[str, Any], plan: dict[str, Any]
) -> Path:
    """Render an audible, beat-locked transition preview.

    Track B is time-stretched to track A's tempo and its downbeat is aligned
    with A's downbeat at the mix point. The crossfader/EQ moves follow the
    planned bars, so the two kick grids stay on top of each other throughout.
    """
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    a_id, b_id = int(track_a["id"]), int(track_b["id"])
    out = PREVIEW_DIR / f"transition_{a_id}_{b_id}.wav"

    points = plan.get("points", {})
    alignment = plan.get("beat_alignment") or tempo_lock(track_a, track_b)
    rate = float(alignment.get("rate") or 1.0)
    rate = max(0.5, min(2.0, rate))
    beat_a = float(alignment.get("beat_interval_a") or 60.0 / float(track_a.get("bpm") or 120))
    bar_a = 4.0 * beat_a

    a_mix_out = float(points.get("a_mix_out") or 0.0)
    b_mix_in = float(points.get("b_mix_in") or 0.0)
    blend_bars = int(points.get("blend_bars") or 8)
    blend_seconds = min(blend_bars * bar_a, 18.0)

    pre_bars = 4
    post_bars = 2
    total = min((pre_bars + blend_bars + post_bars) * bar_a, 26.0)
    n = int(total * SR)

    a_start = max(0.0, a_mix_out - pre_bars * bar_a)
    b_start = max(0.0, b_mix_in - pre_bars * bar_a * rate)

    a = _load_excerpt(str(track_a.get("path") or ""), a_start, total)
    b_original_len = total * rate
    b = _load_excerpt(str(track_b.get("path") or ""), b_start, b_original_len)

    if a is None or b is None:
        # Synced fallback: both guides use the *same* target beatgrid.
        a = _tone(_key_freq(track_a), beat_a, total)
        b = _tone(_key_freq(track_b) * 1.5, beat_a, total)

    if b.size < n:
        b = np.pad(b, (0, n - len(b)))
    b = b[:n]

    # Tempo-lock B to A (phase vocoder keeps the analysed key intact).
    if abs(rate - 1.0) > 0.002:
        import librosa
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                stretched = librosa.effects.time_stretch(b, rate=rate)
        except Exception:
            stretched = b
        if len(stretched) < n:
            stretched = np.pad(stretched, (0, n - len(stretched)))
        b = stretched[:n]

    # Correct residual beat-grid error (< 30% of a beat).
    b, shift_ms = _refine_phase(a, b, beat_a)

    t = np.arange(n) / SR
    t0 = pre_bars * bar_a
    t_end = t0 + blend_seconds

    def smoothstep(x: np.ndarray) -> np.ndarray:
        x = np.clip(x, 0.0, 1.0)
        return x * x * (3.0 - 2.0 * x)

    # B is not playing until its downbeat at t0
    active_b = smoothstep((t - t0 + 0.01) / 0.02)
    to_middle = smoothstep((t - t0) / max(bar_a, 0.1))
    out_b = smoothstep((t - (t_end - 2 * bar_a)) / max(bar_a, 0.1))
    cross_b = np.where(t < t0, 0.0, 0.5 * to_middle + 0.5 * out_b) * active_b
    cross_b = np.clip(cross_b, 0.0, 1.0)

    a_gain = np.sqrt(np.clip(1.0 - cross_b, 0.0, 1.0))
    b_gain = np.sqrt(cross_b)

    swap = smoothstep((t - t0 - bar_a) / max(2 * bar_a, 0.1))
    a_filtered = _bass_eq(a, 1.0 - 0.9 * swap)
    b_filtered = _bass_eq(b, 0.15 + 0.85 * swap)

    mix = a_filtered * a_gain + b_filtered * b_gain
    fade = np.minimum(1.0, np.minimum(t / 0.15, np.clip((total - t) / 0.4, 0.0, 1.0)))
    mix = np.tanh(mix * 1.15) * fade
    pcm = (np.clip(mix, -1.0, 1.0) * 26000).astype(np.int16)

    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())

    out.with_suffix(".txt").write_text(
        f"rate={rate:.5f}\nphase_correction_ms={shift_ms:.1f}\ntarget_bpm={alignment.get('target_bpm')}\n",
        encoding="utf-8",
    )
    return out
