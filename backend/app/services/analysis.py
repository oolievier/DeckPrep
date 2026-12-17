from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

import numpy as np

SUPPORTED_EXTS = {".mp3", ".wav", ".flac", ".aiff", ".aif", ".ogg", ".m4a"}

# Camelot mapping
CAMELOT = {
    "C major": "8B", "G major": "9B", "D major": "10B", "A major": "11B", "E major": "12B", "B major": "1B",
    "F# major": "2B", "Gb major": "2B", "Db major": "3B", "C# major": "3B", "Ab major": "4B", "G# major": "4B",
    "Eb major": "5B", "D# major": "5B", "Bb major": "6B", "A# major": "6B", "F major": "7B",
    "A minor": "8A", "E minor": "9A", "B minor": "10A", "F# minor": "11A", "C# minor": "12A", "G# minor": "1A",
    "Ab minor": "1A", "Eb minor": "2A", "D# minor": "2A", "Bb minor": "3A", "A# minor": "3A", "F minor": "4A",
    "C minor": "5A", "G minor": "6A", "D minor": "7A",
}

PITCH_CLASSES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
# Krumhansl-Kessler profiles
MAJ_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MIN_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return default
        return float(v)
    except Exception:
        return default


def read_metadata(path: str) -> dict[str, Any]:
    meta = {"title": None, "artist": None, "album": None, "duration": None}
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(path, easy=True)
        if audio is None:
            return meta
        if audio.tags:
            def first(key):
                val = audio.tags.get(key)
                if isinstance(val, list):
                    return val[0] if val else None
                return val
            meta["title"] = first("title")
            meta["artist"] = first("artist")
            meta["album"] = first("album")
        if hasattr(audio, "info") and getattr(audio.info, "length", None):
            meta["duration"] = float(audio.info.length)
    except Exception:
        pass
    return meta


def estimate_key(y: np.ndarray, sr: int) -> tuple[str, str, float]:
    """Return (musical_key, camelot, confidence)."""
    import librosa

    chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
    chroma_mean = np.mean(chroma, axis=1)
    if np.allclose(chroma_mean.sum(), 0):
        return ("Unknown", "-", 0.0)
    chroma_mean = chroma_mean / (np.linalg.norm(chroma_mean) + 1e-6)

    scores = []
    for i, pc in enumerate(PITCH_CLASSES):
        maj = np.roll(MAJ_PROFILE, i)
        minr = np.roll(MIN_PROFILE, i)
        maj = maj / (np.linalg.norm(maj) + 1e-6)
        minr = minr / (np.linalg.norm(minr) + 1e-6)
        scores.append((float(np.dot(chroma_mean, maj)), f"{pc} major"))
        scores.append((float(np.dot(chroma_mean, minr)), f"{pc} minor"))
    scores.sort(reverse=True, key=lambda x: x[0])
    best_score, best_key = scores[0]
    second = scores[1][0]
    # confidence based on margin
    margin = max(0.0, best_score - second)
    confidence = float(max(0.25, min(0.98, 0.55 + margin * 4.0)))
    camelot = CAMELOT.get(best_key, "-")
    return best_key, camelot, confidence


def compute_energy_curve(y: np.ndarray, sr: int, duration: float, points: int = 120) -> list[dict[str, float]]:
    import librosa
    if len(y) == 0:
        return []
    frame_length = 2048
    hop_length = 512
    rms = librosa.feature.rms(y=y, frame_length=frame_length, hop_length=hop_length)[0]
    times = librosa.frames_to_time(np.arange(len(rms)), sr=sr, hop_length=hop_length)
    if len(rms) == 0:
        return []
    # normalize 0..1
    rmin, rmax = float(np.min(rms)), float(np.max(rms))
    norm = (rms - rmin) / (rmax - rmin + 1e-9)
    # resample to fixed number of points
    target_times = np.linspace(0, max(duration, times[-1] if len(times) else 0), num=min(points, max(20, len(norm))))
    vals = np.interp(target_times, times, norm)
    # smooth
    if len(vals) >= 5:
        kernel = np.array([1, 2, 3, 2, 1], dtype=float)
        kernel /= kernel.sum()
        pad = 2
        padded = np.pad(vals, (pad, pad), mode="edge")
        vals = np.convolve(padded, kernel, mode="valid")
    return [{"t": round(float(t), 3), "v": round(float(v), 4)} for t, v in zip(target_times, vals)]


def compute_waveform(y: np.ndarray, points: int = 800) -> list[float]:
    if len(y) == 0:
        return []
    # downsample by buckets, store absolute peak
    n = min(points, len(y))
    bucket = max(1, len(y) // n)
    peaks = []
    for i in range(0, len(y), bucket):
        chunk = y[i:i+bucket]
        if len(chunk) == 0:
            continue
        peaks.append(float(np.max(np.abs(chunk))))
        if len(peaks) >= points:
            break
    m = max(peaks) if peaks else 1.0
    return [round(p / (m + 1e-9), 4) for p in peaks]


def detect_segments(duration: float, energy_curve: list[dict[str, float]], beats: list[float]) -> list[dict[str, Any]]:
    if duration <= 0:
        return []
    # derive simple energy-based segments
    if not energy_curve:
        intro_end = min(duration * 0.15, 30)
        outro_start = max(duration * 0.85, duration - 30)
        return [
            {"name": "Intro", "start": 0.0, "end": round(intro_end, 2), "confidence": 0.4},
            {"name": "Main", "start": round(intro_end, 2), "end": round(outro_start, 2), "confidence": 0.4},
            {"name": "Outro", "start": round(outro_start, 2), "end": round(duration, 2), "confidence": 0.4},
        ]

    times = np.array([p["t"] for p in energy_curve])
    vals = np.array([p["v"] for p in energy_curve])
    avg = float(np.mean(vals))
    hi_thresh = avg + 0.12
    lo_thresh = avg - 0.08

    # intro end: first time energy stays above low threshold for a bit after first 10%
    intro_end = min(30.0, duration * 0.2)
    for i in range(len(vals)):
        t = float(times[i])
        if t < 8:
            continue
        window = vals[i:min(len(vals), i + 5)]
        if len(window) and float(np.mean(window)) >= lo_thresh and t > duration * 0.08:
            intro_end = t
            break

    # outro start: last point where energy is still reasonably high before it drops
    outro_start = max(duration - 30.0, duration * 0.8)
    for i in range(len(vals) - 5, int(len(vals) * 0.55), -1):
        window = vals[i:min(len(vals), i + 5)]
        if float(np.mean(window)) >= lo_thresh:
            outro_start = float(times[i])
            break

    # peak region: highest energy window
    win = max(3, len(vals) // 10)
    best_i = int(np.argmax([np.mean(vals[i:i+win]) for i in range(0, max(1, len(vals)-win))]))
    peak_start = float(times[best_i])
    peak_end = float(times[min(len(times)-1, best_i + win)])

    # snap to nearest beat for nicer alignment
    def snap(t: float) -> float:
        if not beats:
            return round(t, 2)
        arr = np.array(beats)
        idx = int(np.argmin(np.abs(arr - t)))
        return round(float(arr[idx]), 2)

    intro_end = snap(intro_end)
    outro_start = snap(outro_start)
    peak_start = snap(peak_start)
    peak_end = snap(peak_end)

    # clamp/order
    intro_end = max(4.0, min(intro_end, duration * 0.45))
    outro_start = max(intro_end + 8.0, min(outro_start, duration - 5.0))
    peak_start = max(intro_end, min(peak_start, outro_start - 4.0))
    peak_end = max(peak_start + 4.0, min(peak_end, outro_start))

    segments = [
        {"name": "Intro", "start": 0.0, "end": round(intro_end, 2), "confidence": 0.72},
        {"name": "Build/Main", "start": round(intro_end, 2), "end": round(peak_start, 2), "confidence": 0.62},
        {"name": "Peak/Drop", "start": round(peak_start, 2), "end": round(peak_end, 2), "confidence": 0.66},
        {"name": "Outro", "start": round(outro_start, 2), "end": round(duration, 2), "confidence": 0.72},
    ]
    # remove degenerate
    cleaned = []
    for s in segments:
        if s["end"] - s["start"] >= 2.0:
            cleaned.append(s)
    # ensure coverage by adding main gap if needed
    if cleaned and cleaned[-1]["end"] < duration - 1:
        cleaned[-1]["end"] = round(duration, 2)
    return cleaned


def suggest_cues(duration: float, beats: list[float], segments: list[dict[str, Any]], energy_curve: list[dict[str, float]]) -> list[dict[str, Any]]:
    if duration <= 0:
        return []
    def snap(t: float) -> float:
        if not beats:
            return round(max(0.0, min(duration, t)), 2)
        arr = np.array(beats)
        idx = int(np.argmin(np.abs(arr - t)))
        return round(float(arr[idx]), 2)

    def seg(name: str):
        for s in segments:
            if s["name"].lower().startswith(name.lower()):
                return s
        return None

    intro = seg("Intro")
    peak = seg("Peak")
    outro = seg("Outro")
    main = seg("Build")

    cues = []
    # first beat / load
    first = beats[0] if beats else 0.0
    cues.append({"name": "Load / First Beat", "time": snap(first), "color": "#4CC9FF", "kind": "load", "source": "auto"})
    # mix in at end of intro
    mix_in_t = intro["end"] if intro else min(16.0, duration * 0.15)
    cues.append({"name": "Mix In (end intro)", "time": snap(mix_in_t), "color": "#7CFF6B", "kind": "mix_in", "source": "auto"})
    # peak
    peak_t = peak["start"] if peak else duration * 0.45
    cues.append({"name": "Peak / Drop", "time": snap(peak_t), "color": "#FFB454", "kind": "peak", "source": "auto"})
    # mix out
    mix_out_t = outro["start"] if outro else max(duration - 20.0, duration * 0.8)
    cues.append({"name": "Mix Out (outro start)", "time": snap(mix_out_t), "color": "#FF6B8A", "kind": "mix_out", "source": "auto"})

    # dedupe by close times
    unique = []
    for c in cues:
        if all(abs(c["time"] - u["time"]) > 1.0 for u in unique):
            unique.append(c)
    unique.sort(key=lambda x: x["time"])
    return unique


def analyze_track(path: str) -> dict[str, Any]:
    import librosa

    y, sr = librosa.load(path, sr=22050, mono=True)
    duration = float(librosa.get_duration(y=y, sr=sr))

    # tempo/beats
    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr, units="frames")
    beat_times = [round(float(t), 3) for t in librosa.frames_to_time(beat_frames, sr=sr)]
    bpm = float(tempo) if not isinstance(tempo, (list, np.ndarray)) else float(tempo[0])
    # normalize bpm to common DJ range
    raw_bpm = bpm if bpm > 0 else 120.0
    bpm = raw_bpm
    while bpm < 70:
        bpm *= 2
    while bpm > 180:
        bpm /= 2
    factor = bpm / raw_bpm
    # Keep the beatgrid in sync with the normalized BPM. librosa frequently
    # returns half-time (e.g. 64 BPM for a 128 BPM track); without this the
    # stored BPM and the stored beat positions describe different grids.
    if beat_times and factor >= 1.5:
        steps = int(round(factor))
        dense: list[float] = []
        for i, t in enumerate(beat_times[:-1]):
            dense.append(t)
            for s in range(1, steps):
                dense.append(round(t + (beat_times[i + 1] - t) * s / steps, 3))
        dense.append(beat_times[-1])
        beat_times = dense
    elif beat_times and factor <= 0.75:
        steps = max(2, int(round(1.0 / factor)))
        beat_times = [t for i, t in enumerate(beat_times) if i % steps == 0]
    bpm_conf = 0.55
    if beat_times:
        intervals = np.diff(beat_times)
        if len(intervals) > 4:
            std = float(np.std(intervals))
            bpm_conf = float(max(0.35, min(0.95, 0.9 - std * 1.5)))
            # derive BPM from the actual grid so analysis and mixing agree
            median_interval = float(np.median(intervals))
            if 0.25 < median_interval < 1.0:
                bpm = 60.0 / median_interval

    key, camelot, key_conf = estimate_key(y, sr)
    energy_curve = compute_energy_curve(y, sr, duration)
    overall_energy = float(np.mean([p["v"] for p in energy_curve])) if energy_curve else 0.0
    waveform = compute_waveform(y)
    segments = detect_segments(duration, energy_curve, beat_times)
    cues = suggest_cues(duration, beat_times, segments, energy_curve)

    return {
        "duration": round(duration, 3),
        "bpm": round(bpm, 2),
        "bpm_confidence": round(bpm_conf, 3),
        "musical_key": key,
        "camelot": camelot,
        "key_confidence": round(key_conf, 3),
        "energy": round(overall_energy, 4),
        "energy_curve": energy_curve,
        "beats": beat_times,
        "segments": segments,
        "waveform": waveform,
        "cues": cues,
        "analysis_status": "done",
        "analysis_error": None,
    }
