from __future__ import annotations

import struct
import wave
from pathlib import Path
from typing import Any

import numpy as np

from ..db import DATA_DIR

PREVIEW_DIR = DATA_DIR / "transition_previews"


def _load(path: str, sr: int = 22050) -> np.ndarray:
    import librosa
    y, _ = librosa.load(path, sr=sr, mono=True)
    return y


def _tone(freq: float, bpm: float, seconds: float, sr: int = 22050, amp: float = 0.35) -> np.ndarray:
    t = np.arange(int(seconds * sr)) / sr
    beat = 60.0 / max(bpm, 40.0)
    phase = (t % beat) / beat
    env = np.exp(-phase * 5.0)
    # a few harmonics so the EQ filter is audible
    y = amp * env * (
        np.sin(2 * np.pi * freq * t) +
        0.45 * np.sin(2 * np.pi * freq * 2 * t) +
        0.22 * np.sin(2 * np.pi * freq * 3 * t)
    )
    return y.astype(np.float32)


def _lowpass_sim(y: np.ndarray, mix: float) -> np.ndarray:
    """Simple one-pole low-pass simulation for 'bass cut' audibility."""
    out = np.empty_like(y)
    alpha = 0.06 + 0.9 * mix
    prev = 0.0
    for i, v in enumerate(y):
        prev = prev + alpha * (v - prev)
        out[i] = prev
    return out


def _eq_curve(y: np.ndarray, bass_gain: float) -> np.ndarray:
    # gentle bass emphasis/cut using overlapping moving average
    if bass_gain >= 1.0:
        return y
    window = 80
    if len(y) < window:
        return y * bass_gain
    kernel = np.ones(window) / window
    bass = np.convolve(y, kernel, mode="same")
    highs = y - bass
    return bass * bass_gain + highs


def generate_transition_preview(track_a: dict[str, Any], track_b: dict[str, Any], plan: dict[str, Any]) -> Path:
    """Generate a short audible WAV that demonstrates the planned transition.

    It uses the real audio when available; otherwise it synthesizes a kick/harmonic
    guide from the analyzed BPM/key. This is a practice/preview aid, not a render
    of the exact final mix.
    """
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    a_id = int(track_a["id"]); b_id = int(track_b["id"])
    out = PREVIEW_DIR / f"transition_{a_id}_{b_id}.wav"

    sr = 22050
    bpm_a = float(track_a.get("bpm") or 120)
    bpm_b = float(track_b.get("bpm") or bpm_a)
    bar_a = 60.0 / max(bpm_a, 1) * 4
    duration = max(8.0, float(plan.get("points", {}).get("blend_bars", 16)) * bar_a)
    duration = min(duration, 22.0)

    # try real audio excerpts around mix points; fall back to tonal guides
    def excerpt(track: dict[str, Any], start: float, seconds: float) -> np.ndarray:
        path = track.get("path")
        if path:
            try:
                y, _ = __import__("librosa").load(path, sr=sr, mono=True, offset=max(0.0, start), duration=seconds)
                if len(y) > sr * 0.5:
                    y = y[: int(sr * seconds)]
                    if len(y) < int(sr * seconds):
                        y = np.pad(y, (0, int(sr * seconds) - len(y)))
                    return y
            except Exception:
                pass
        # fallback tone based on camelot/key letter
        key = str(track.get("camelot") or "8A")
        base = {"A": 220.0, "B": 246.94, "C": 261.63, "D": 293.66, "E": 329.63, "F": 349.23, "G": 392.0, "8": 261.63, "9": 293.66, "10": 329.63, "11": 349.23, "12": 392.0, "1": 220.0, "2": 246.94, "3": 261.63, "4": 293.66, "5": 329.63, "6": 349.23, "7": 392.0}.get(key[:1], 261.63)
        return _tone(base, bpm_a if track is track_a else bpm_b, seconds, sr)

    a_start = float(plan.get("points", {}).get("a_window_start", 0))
    b_start = float(plan.get("points", {}).get("b_window_start", 0))
    a = excerpt(track_a, a_start, duration)
    b = excerpt(track_b, b_start, duration)

    # crossfader curve matching timeline
    n = len(a)
    t = np.arange(n) / sr
    p = np.clip(t / duration, 0, 1)
    # start around A, middle around 45%, B by end with a bass-swap dip in A
    cross_b = np.clip((p - 0.15) / 0.7, 0, 1)
    cross_b = cross_b * cross_b * (3 - 2 * cross_b)  # smoothstep
    a_gain = np.sqrt(np.clip(1 - cross_b, 0, 1))
    b_gain = np.sqrt(np.clip(cross_b, 0, 1))

    # audible bass swap: A low EQ down, B low EQ up around middle
    swap = np.clip((p - 0.42) / 0.18, 0, 1)
    # apply the swap as sampled gain over time (vectorized)
    def apply_bass_gain(y: np.ndarray, gain: np.ndarray) -> np.ndarray:
        if len(y) < 80:
            return y * gain[:len(y)]
        padded = np.pad(y, (40, 40), mode="edge")
        bass = np.convolve(padded, np.ones(80) / 80, mode="valid")[:len(y)]
        highs = y - bass
        return bass * gain[:len(y)] + highs

    a_filtered = apply_bass_gain(a, 1.0 - 0.9 * swap)
    b_filtered = apply_bass_gain(b, 0.15 + 0.85 * swap)

    mix = a_filtered * a_gain + b_filtered * b_gain
    # gentle master fade at edges
    fade = np.minimum(1.0, np.minimum(t / 0.25, (duration - t) / 0.5))
    mix *= np.clip(fade, 0, 1)
    mix = np.tanh(mix * 1.2)
    pcm = (mix * 26000).astype(np.int16)

    with wave.open(str(out), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return out
