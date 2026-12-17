from __future__ import annotations

import json
import math
import wave
import warnings
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np

from ..db import DATA_DIR, get_conn

SR = 22050
MIX_DIR = DATA_DIR / "club_mixes"


def _fft_bpm(track: dict[str, Any]) -> float:
    beats = track.get("beats") or []
    if len(beats) >= 4:
        diffs = np.diff(np.asarray(beats, dtype=float))
        diffs = diffs[(diffs > 0.2) & (diffs < 2.0)]
        if len(diffs):
            return float(60.0 / np.median(diffs))
    return float(track.get("bpm") or 120.0)


def _camelot_parts(value: Any) -> tuple[int, str] | None:
    text = str(value or "").strip().upper()
    digits = "".join(ch for ch in text if ch.isdigit())
    if not digits:
        return None
    number = int(digits)
    if number < 1 or number > 12:
        return None
    mode = "B" if "B" in text else "A"
    return number, mode


def camelot_compatibility(a: dict[str, Any], b: dict[str, Any]) -> tuple[float, str]:
    """Return (0..1 score, label) for a harmonic transition A -> B."""
    ca, cb = _camelot_parts(a.get("camelot")), _camelot_parts(b.get("camelot"))
    if not ca or not cb:
        return 0.6, "unknown key"
    na, ma = ca
    nb, mb = cb
    distance = min(abs(na - nb), 12 - abs(na - nb))
    if na == nb and ma == mb:
        return 1.0, "perfect unison"
    if na == nb and ma != mb:
        return 0.95, "relative major/minor"
    if distance == 1 and ma == mb:
        return 0.9, "+/-1 Camelot step"
    if distance == 1 and ma != mb:
        return 0.7, "adjacent relative"
    if distance <= 2:
        return 0.45, "distant key"
    return 0.25, "key clash"


def _smooth(x: np.ndarray) -> np.ndarray:
    x = np.clip(np.asarray(x, dtype=float), 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def _normalize_loudness(y: np.ndarray, target_rms: float = 0.16) -> np.ndarray:
    """Match every deck to the same RMS level so blends don't jump in volume."""
    rms = float(np.sqrt(np.mean(np.square(y, dtype=np.float64)))) if y.size else 0.0
    if rms < 1e-4:
        return y.astype(np.float32)
    gain = float(np.clip(target_rms / rms, 0.2, 8.0))
    out = (y * gain).astype(np.float32)
    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > 0.98:
        out *= 0.98 / peak
    return out


def _master(y: np.ndarray) -> np.ndarray:
    """Memoryless master glue, applied identically to bodies and transitions."""
    return np.tanh(y * 1.05).astype(np.float32)


def _onset_envelope(y: np.ndarray, hop: int = 128) -> np.ndarray:
    import librosa

    if y.size < hop * 4:
        return np.zeros(0, dtype=float)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        env = librosa.onset.onset_strength(y=y, sr=SR, hop_length=hop)
    env = np.nan_to_num(np.asarray(env, dtype=float))
    if env.size < 3:
        return env
    std = float(env.std()) or 1.0
    return (env - float(env.mean())) / std


def _phase_advance(anchor: np.ndarray, moving: np.ndarray, beat_seconds: float, hop: int = 128) -> float:
    """Return seconds to advance the moving excerpt so its onsets lock to anchor."""
    oa = _onset_envelope(anchor, hop)
    ob = _onset_envelope(moving, hop)
    if oa.size < 8 or ob.size < 8:
        return 0.0
    corr = np.correlate(oa, ob, mode="full")
    center = len(ob) - 1
    search = max(2, int((beat_seconds * 0.35) * SR / hop))
    lo = max(0, center - search)
    hi = min(len(corr), center + search + 1)
    if hi <= lo:
        return 0.0
    lag_frames = int(np.argmax(corr[lo:hi]) + lo) - center
    advance = -lag_frames * hop / SR
    # keep the correction musical (well under one beat)
    limit = beat_seconds * 0.45
    return float(np.clip(advance, -limit, limit))


def _snap(t: float, candidates: np.ndarray) -> float:
    if candidates.size == 0:
        return round(float(t), 3)
    return round(float(candidates[np.argmin(np.abs(candidates - t))]), 3)


def _cue_time(deck: dict[str, Any], kinds: tuple[str, ...], fallback: float) -> float:
    for cue in deck.get("cues", []):
        if str(cue.get("kind") or "").lower() in kinds:
            return float(cue.get("time") or 0.0)
    return fallback


def _load_track(track_id: int) -> dict[str, Any]:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM tracks WHERE id=?", (track_id,)).fetchone()
        if not row:
            raise ValueError(f"Track {track_id} not found")
        track = dict(row)
        for key in ("beats", "segments", "energy_curve", "waveform"):
            value = track.get(key)
            if isinstance(value, str) and value:
                try:
                    track[key] = json.loads(value)
                except Exception:
                    track[key] = []
            elif not value:
                track[key] = []
        track["cues"] = [
            dict(c) for c in conn.execute(
                "SELECT * FROM cues WHERE track_id=? ORDER BY time", (track_id,)
            ).fetchall()
        ]
    finally:
        conn.close()
    return track


def _prepare_meta(track: dict[str, Any], master_bpm: float) -> dict[str, Any]:
    """Compute the master-grid timeline for a track without decoding audio."""
    raw_bpm = _fft_bpm(track)
    rate = float(np.clip(master_bpm / max(raw_bpm, 1.0), 0.5, 2.0))
    raw_duration = float(track.get("duration") or 0.0)
    if raw_duration <= 0 and track.get("beats"):
        raw_duration = float(track["beats"][-1]) + 60.0 / max(raw_bpm, 1.0)
    duration = raw_duration / rate

    beats = np.asarray(track.get("beats") or [], dtype=float) / rate
    beats = beats[(beats >= 0) & (beats <= duration + 0.1)]
    downbeats = beats[::4]
    if downbeats.size < 2 and duration > 1.0:
        interval = 60.0 / master_bpm
        downbeats = np.arange(0.0, duration, interval * 4.0)

    fallback_outro = max(duration - 8.0, duration * 0.85)
    fallback_in = min(16.0, duration * 0.15)
    mix_in = _cue_time(track, ("mix_in", "mix in (end intro)"), fallback_in) / rate
    mix_out = _cue_time(track, ("mix_out", "mix out (outro start)"), fallback_outro) / rate
    load = _cue_time(track, ("load", "load / first beat"), 0.0) / rate

    mix_in = float(np.clip(mix_in, 0.0, max(0.0, duration - 1.0)))
    mix_out = float(np.clip(mix_out, mix_in + 1.0, duration))
    load = float(np.clip(load, 0.0, mix_in))

    return {
        "id": int(track["id"]),
        "path": str(track.get("path") or ""),
        "filename": track.get("filename") or track.get("title") or f"Track {track['id']}",
        "title": track.get("title") or track.get("filename") or f"Track {track['id']}",
        "duration": duration,
        "raw_duration": raw_duration,
        "rate": rate,
        "beats": beats,
        "downbeats": downbeats,
        "mix_in": _snap(mix_in, downbeats),
        "mix_out": _snap(mix_out, downbeats),
        "load": _snap(load, downbeats),
        "camelot": track.get("camelot"),
        "energy": float(track.get("energy") or 0.5),
        "bpm": raw_bpm,
    }


class _DeckCache:
    """Load and time-stretch at most a few tracks at a time."""

    def __init__(self, master_bpm: float, capacity: int = 4):
        self.master_bpm = master_bpm
        self.capacity = capacity
        self._items: OrderedDict[int, dict[str, Any]] = OrderedDict()

    def get(self, meta: dict[str, Any]) -> dict[str, Any]:
        tid = meta["id"]
        if tid in self._items:
            self._items.move_to_end(tid)
            return self._items[tid]

        import librosa

        try:
            y, _ = librosa.load(meta["path"], sr=SR, mono=True)
        except Exception as exc:
            raise ValueError(f"Cannot decode {meta['filename']}: {exc}") from exc
        if y.size == 0:
            raise ValueError(f"Empty audio for {meta['title']}")
        rate = meta["rate"]
        if abs(rate - 1.0) > 0.002:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                try:
                    y = librosa.effects.time_stretch(y, rate=rate)
                except Exception:
                    pass
        y = _normalize_loudness(np.asarray(y, dtype=np.float32))
        deck = dict(meta)
        deck["y"] = y
        deck["duration"] = len(deck["y"]) / SR
        self._items[tid] = deck
        while len(self._items) > self.capacity:
            self._items.popitem(last=False)
        return deck


def choose_overlap_bars(a: dict[str, Any], b: dict[str, Any], bar: float) -> tuple[int, list[str]]:
    """Pick a club-realistic overlap length in bars."""
    notes: list[str] = []
    key_score, key_label = camelot_compatibility(a, b)
    bpm_diff = abs(a["bpm"] - b["bpm"])
    energy_jump = abs(a["energy"] - b["energy"])

    bars = 16
    if key_score >= 0.9 and bpm_diff <= 3:
        bars = 24
        notes.append(f"Long 24-bar blend — {key_label}, near-identical tempo")
    elif key_score >= 0.7 and bpm_diff <= 6:
        bars = 16
        notes.append(f"Classic 16-bar blend — {key_label}")
    elif key_score >= 0.45:
        bars = 8
        notes.append(f"Short 8-bar blend — {key_label}")
    else:
        bars = 4
        notes.append(f"Quick cut — {key_label}, avoid a long harmonic clash")

    if energy_jump > 0.3:
        bars = max(4, bars // 2)
        notes.append("Large energy jump: shortened overlap with a filter sweep")
    if bpm_diff > 10:
        bars = max(4, bars // 2)
        notes.append("Large tempo difference: shortened overlap")

    # stay inside both phrases
    max_bars = min(a["mix_out"] / bar, b["mix_in"] / bar, 32.0)
    bars = int(max(2, min(bars, max_bars)))
    return bars, notes


def _geometry(a: dict[str, Any], b: dict[str, Any], bars: int, bar: float) -> dict[str, float]:
    overlap = bars * bar
    swap = min(overlap / 2.0, a["mix_out"] * 0.98, b["mix_in"] * 0.98)
    swap = max(swap, min(bar, overlap / 2.0))
    a_start = max(0.0, _snap(a["mix_out"] - swap, a["downbeats"]))
    b_start = max(0.0, _snap(b["mix_in"] - swap, b["downbeats"]))
    a_start = min(a_start, max(0.0, a["duration"] - overlap - 0.05))
    b_start = min(b_start, max(0.0, b["duration"] - overlap - 0.05))
    return {
        "overlap": overlap,
        "swap": swap,
        "a_start": a_start,
        "b_start": b_start,
        "post": overlap - swap,
    }


def _deck_filter(
    y: np.ndarray,
    bass_gain: np.ndarray,
    tone_cutoff: np.ndarray,
    block: int = 2048,
) -> np.ndarray:
    """Time-varying bass control + low-pass filter sweep, without clicks."""
    from scipy.signal import lfilter

    out = np.empty_like(y, dtype=np.float32)
    n = len(y)
    zi_bass = np.zeros(1, dtype=float)
    zi_tone = np.zeros(1, dtype=float)
    a_bass = 1.0 - math.exp(-2.0 * math.pi * 180.0 / SR)
    for i in range(0, n, block):
        seg = y[i:i + block]
        if seg.size == 0:
            break
        bass, zi_bass = lfilter([a_bass], [1.0, -(1.0 - a_bass)], seg, zi=zi_bass)
        highs = seg - bass
        gain = float(np.mean(bass_gain[i:i + block]))
        processed = bass * gain + highs

        cutoff = float(np.clip(np.mean(tone_cutoff[i:i + block]), 120.0, SR * 0.49))
        a_tone = min(0.99, 1.0 - math.exp(-2.0 * math.pi * cutoff / SR))
        wet, zi_tone = lfilter([a_tone], [1.0, -(1.0 - a_tone)], processed, zi=zi_tone)
        # Fully open = exact dry signal, so the start/end of a blend splice
        # transparently into the unprocessed body of the same track.
        open_amount = float(np.clip((cutoff - 6000.0) / 4500.0, 0.0, 1.0))
        out[i:i + block] = (wet * (1.0 - open_amount) + processed * open_amount).astype(np.float32)
    return out


def _excerpt(deck: dict[str, Any], start: float, seconds: float) -> np.ndarray:
    y = deck["y"]
    i = int(max(0.0, start) * SR)
    n = int(max(0.0, seconds) * SR)
    seg = y[i:i + n].astype(np.float32).copy()
    if seg.size < n:
        seg = np.pad(seg, (0, n - seg.size))
    return seg


def _render_transition(
    a: dict[str, Any],
    b: dict[str, Any],
    c: dict[str, Any] | None,
    geom: dict[str, float],
    bar: float,
    layer_bars: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    overlap = geom["overlap"]
    swap = geom["swap"]
    n = int(overlap * SR)
    t = np.arange(n, dtype=np.float32) / SR

    a_audio = _excerpt(a, geom["a_start"], overlap)
    b_start = geom["b_start"]
    b_audio = _excerpt(b, b_start, overlap)

    # Correct residual beat-grid error (a few ms) so the two kicks coincide.
    advance = _phase_advance(a_audio, b_audio, bar / 4.0)
    if abs(advance) > 0.002:
        b_start = float(np.clip(b_start + advance, 0.0, max(0.0, b["duration"] - overlap - 0.05)))
        b_audio = _excerpt(b, b_start, overlap)
    geom = dict(geom)
    geom["b_start"] = b_start

    x = _smooth(t / max(overlap, 0.1))
    a_gain = np.sqrt(np.clip(1.0 - x, 0.0, 1.0))
    b_gain = np.sqrt(np.clip(x, 0.0, 1.0))

    # bass swap happens at the middle of the overlap
    swap_progress = _smooth((t - swap * 0.35) / max(swap * 0.9, 0.1))
    a_bass = 1.0 - 0.92 * swap_progress
    b_bass = 0.08 + 0.92 * swap_progress

    a_cut = 18000.0 * np.exp(-3.0 * t / max(overlap, 0.1)) + 900.0
    b_cut = 900.0 + 17100.0 * _smooth(t / max(overlap, 0.1))

    a_filtered = _deck_filter(a_audio, a_bass, a_cut) * a_gain
    b_filtered = _deck_filter(b_audio, b_bass, b_cut) * b_gain
    mix = a_filtered + b_filtered

    layer = None
    if c is not None and layer_bars > 0:
        layer_len = layer_bars * bar
        layer_start = max(0.0, overlap - layer_len)
        i0 = int(layer_start * SR)
        c_start = c["downbeats"][0] if c["downbeats"].size else 0.0
        c_audio = _excerpt(c, c_start, layer_len)
        if i0 < n:
            anchor = a_audio[i0:i0 + c_audio.size]
            if anchor.size == c_audio.size:
                advance_c = _phase_advance(anchor, c_audio, bar / 4.0)
                if abs(advance_c) > 0.002:
                    c_start = float(np.clip(c_start + advance_c, 0.0, max(0.0, c["duration"] - layer_len - 0.05)))
                    c_audio = _excerpt(c, c_start, layer_len)
        ct = np.arange(c_audio.size, dtype=np.float32) / SR
        ramp = 0.30 * _smooth(ct / max(layer_len, 0.1))
        c_filtered = _deck_filter(
            c_audio,
            np.full(c_audio.size, 0.0),
            np.full(c_audio.size, 1600.0),
        ) * ramp
        end = min(n, i0 + c_audio.size)
        mix[i0:end] += c_filtered[:end - i0]
        layer = {
            "track": c["title"],
            "track_id": c["id"],
            "starts_at": round(layer_start, 2),
            "bars": layer_bars,
            "max_gain": 0.30,
        }

    # No edge fades here: the caller splices this segment between matching
    # samples of the same decks, so a fade would create an audible dip/click.
    meta = {
        "overlap_seconds": round(overlap, 2),
        "swap_at": round(swap, 2),
        "a_start": round(geom["a_start"], 2),
        "b_start": round(geom["b_start"], 2),
        "layer": layer,
    }
    return mix.astype(np.float32), meta


def _pcm(y: np.ndarray) -> bytes:
    return (np.clip(y, -1.0, 1.0) * 26000).astype(np.int16).tobytes()


def render_club_mix(setlist_id: int, max_tracks: int | None = None) -> dict[str, Any]:
    """Render a continuous, beat-locked club mix for a setlist."""
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT t.id FROM setlist_items si
            JOIN tracks t ON t.id = si.track_id
            WHERE si.setlist_id=? ORDER BY si.position, si.id
            """,
            (setlist_id,),
        ).fetchall()
    finally:
        conn.close()
    ids = [int(r["id"]) for r in rows]
    if max_tracks:
        ids = ids[:max_tracks]
    if not ids:
        raise ValueError("Setlist has no tracks")
    if len(ids) == 1:
        raise ValueError("Add at least two tracks for a mix")

    tracks = [_load_track(i) for i in ids]
    master_bpm = float(np.median([_fft_bpm(t) for t in tracks]))
    master_bpm = float(np.clip(master_bpm, 70.0, 180.0))
    bar = 4.0 * 60.0 / master_bpm

    metas = [_prepare_meta(t, master_bpm) for t in tracks]
    transitions: list[dict[str, Any]] = []
    warnings: list[str] = []
    for i in range(len(metas) - 1):
        bars, notes = choose_overlap_bars(metas[i], metas[i + 1], bar)
        geom = _geometry(metas[i], metas[i + 1], bars, bar)
        key_score, key_label = camelot_compatibility(metas[i], metas[i + 1])
        transitions.append({
            "from": metas[i]["title"],
            "to": metas[i + 1]["title"],
            "from_id": metas[i]["id"],
            "to_id": metas[i + 1]["id"],
            "bars": bars,
            "key_label": key_label,
            "key_score": round(key_score, 2),
            "notes": notes,
            "geometry": geom,
        })
        warnings.extend(f"{metas[i]['title']} → {metas[i + 1]['title']}: {n}" for n in notes)
        if key_score < 0.45:
            warnings.append(f"{metas[i]['title']} → {metas[i + 1]['title']}: harmonic clash kept short on purpose")
    for meta in metas:
        pitch = (meta["rate"] - 1.0) * 100.0
        if abs(pitch) > 8.0:
            warnings.append(
                f"{meta['title']}: {pitch:+.1f}% tempo shift to fit the master grid — may sound stretched"
            )

    cache = _DeckCache(master_bpm)
    MIX_DIR.mkdir(parents=True, exist_ok=True)
    out = MIX_DIR / f"setlist_{setlist_id}_clubmix.wav"
    events: list[dict[str, Any]] = []
    total_samples = 0

    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)

        def write(part: np.ndarray) -> None:
            nonlocal total_samples
            if part.size == 0:
                return
            # The same memoryless master glue is applied to bodies and blends,
            # so the splice points are seamless in level and timbre.
            w.writeframes(_pcm(_master(part)))
            total_samples += int(part.size)

        cursor = metas[0]["load"]
        events.append({"at": 0.0, "event": "start", "track": metas[0]["title"], "track_id": metas[0]["id"]})

        for i, tr in enumerate(transitions):
            meta_a, meta_b = metas[i], metas[i + 1]
            geom = tr["geometry"]
            deck_a = cache.get(meta_a)
            body_len = max(0.0, geom["a_start"] - cursor)
            if body_len > 0:
                body_at = round(total_samples / SR, 2)
                write(_excerpt(deck_a, cursor, body_len))
                events.append({
                    "at": body_at,
                    "event": "body",
                    "track": meta_a["title"],
                    "track_id": meta_a["id"],
                    "seconds": round(body_len, 2),
                })

            deck_b = cache.get(meta_b)
            deck_c = None
            layer_bars = 0
            if i + 2 < len(metas) and camelot_compatibility(meta_b, metas[i + 2])[0] >= 0.45:
                deck_c = cache.get(metas[i + 2])
                layer_bars = 4

            segment, seg_meta = _render_transition(deck_a, deck_b, deck_c, geom, bar, layer_bars)
            segment_at = round(total_samples / SR, 2)
            write(segment)
            events.append({
                "at": segment_at,
                "event": "transition",
                "from": meta_a["title"],
                "to": meta_b["title"],
                "from_id": meta_a["id"],
                "to_id": meta_b["id"],
                **seg_meta,
            })

            cursor = min(seg_meta["b_start"] + geom["overlap"], deck_b["duration"])

        last_meta = metas[-1]
        last_deck = cache.get(last_meta)
        tail = max(0.0, min(last_deck["duration"], last_meta["mix_out"] + 8.0 * bar) - cursor)
        if tail > 0:
            outro_at = round(total_samples / SR, 2)
            write(_excerpt(last_deck, cursor, tail))
            events.append({
                "at": outro_at,
                "event": "outro",
                "track": last_meta["title"],
                "track_id": last_meta["id"],
                "seconds": round(tail, 2),
            })

    duration = total_samples / SR
    meta = {
        "setlist_id": setlist_id,
        "master_bpm": round(master_bpm, 2),
        "bar_seconds": round(bar, 3),
        "duration_seconds": round(duration, 2),
        "tracks": [d["title"] for d in metas],
        "track_details": [
            {
                "index": i + 1,
                "id": d["id"],
                "title": d["title"],
                "bpm": round(d["bpm"], 2),
                "camelot": d["camelot"],
                "duration": round(d["duration"], 2),
                "mix_in": round(d["mix_in"], 2),
                "mix_out": round(d["mix_out"], 2),
                "pitch_percent": round((d["rate"] - 1.0) * 100.0, 2),
            }
            for i, d in enumerate(metas)
        ],
        "pitch_percent": [
            round((d["rate"] - 1.0) * 100.0, 2) for d in metas
        ],
        "events": events,
        "transitions": [
            {k: v for k, v in tr.items() if k != "geometry"}
            for tr in transitions
        ],
        "warnings": warnings,
        "three_deck_layers": sum(
            1 for e in events if e["event"] == "transition" and e.get("layer")
        ),
    }
    out.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {"path": str(out), "url": f"/api/club-mixes/{out.name}", "metadata": meta}
