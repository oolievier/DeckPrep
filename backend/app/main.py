from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from .db import DATA_DIR, get_conn, init_db
from .services.analysis import SUPPORTED_EXTS, analyze_track, read_metadata
from .services.setlist import find_perfect_order, generate_auto_setlist, transition_score
from .services.transitions import build_transition_plan
from .services.transition_audio import generate_transition_preview
from .services.club_mix import MIX_DIR, render_club_mix
from .services.export import (
    export_csv, export_generic_dj_csv, export_json, export_m3u8, export_mixxx_csv, export_pdf, export_rekordbox_xml
)

app = FastAPI(title="DeckPrep API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    allow_private_network=True,  # Vercel HTTPS UI -> local backend (Chrome PNA)
)

UPLOAD_DIR = DATA_DIR / "uploads"
EXPORT_DIR = DATA_DIR / "exports"


@app.on_event("startup")
def _startup() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    init_db()


def row_to_track(row) -> dict[str, Any]:
    d = dict(row)
    for k in ["energy_curve", "beats", "segments", "waveform"]:
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except Exception:
                pass
    return d


def get_track_or_404(track_id: int):
    conn = get_conn()
    row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(404, "Track not found")
    cues = conn.execute("SELECT * FROM cues WHERE track_id = ? ORDER BY time", (track_id,)).fetchall()
    conn.close()
    track = row_to_track(row)
    track["cues"] = [dict(c) for c in cues]
    return track


def _analyze_and_store(track_id: int, path: str) -> None:
    conn = get_conn()
    try:
        result = analyze_track(path)
        conn.execute(
            """
            UPDATE tracks SET duration=?, bpm=?, bpm_confidence=?, musical_key=?, camelot=?, key_confidence=?,
            energy=?, energy_curve=?, beats=?, segments=?, waveform=?, analysis_status=?, analysis_error=?
            WHERE id=?
            """,
            (
                result["duration"], result["bpm"], result["bpm_confidence"], result["musical_key"], result["camelot"],
                result["key_confidence"], result["energy"], json.dumps(result["energy_curve"]), json.dumps(result["beats"]),
                json.dumps(result["segments"]), json.dumps(result["waveform"]), result["analysis_status"], result["analysis_error"],
                track_id,
            ),
        )
        conn.execute("DELETE FROM cues WHERE track_id = ? AND source = 'auto'", (track_id,))
        for c in result["cues"]:
            conn.execute(
                "INSERT INTO cues (track_id, name, time, color, source, kind) VALUES (?, ?, ?, ?, ?, ?)",
                (track_id, c["name"], c["time"], c.get("color", "#4CC9FF"), "auto", c.get("kind", "cue")),
            )
        conn.commit()
    except Exception as e:
        conn.execute("UPDATE tracks SET analysis_status='error', analysis_error=? WHERE id=?", (str(e), track_id))
        conn.commit()
    finally:
        conn.close()


@app.get("/api/health")
def health():
    return {"ok": True, "name": "DeckPrep"}


@app.get("/api/tracks")
def list_tracks():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM tracks ORDER BY created_at DESC, id DESC").fetchall()
    tracks = []
    for r in rows:
        t = row_to_track(r)
        cue_count = conn.execute("SELECT COUNT(*) as c FROM cues WHERE track_id=?", (t["id"],)).fetchone()["c"]
        t["cue_count"] = cue_count
        # keep list light
        for k in ["energy_curve", "beats", "waveform"]:
            if isinstance(t.get(k), list):
                t.pop(k, None)
        tracks.append(t)
    conn.close()
    return {"tracks": tracks}


@app.post("/api/tracks/upload")
async def upload_tracks(background: BackgroundTasks, files: list[UploadFile] = File(...)):
    created = []
    for f in files:
        name = os.path.basename(f.filename or "upload")
        ext = Path(name).suffix.lower()
        if ext not in SUPPORTED_EXTS:
            continue
        dest = UPLOAD_DIR / f"{uuid.uuid4().hex}_{name}"
        with dest.open("wb") as out:
            shutil.copyfileobj(f.file, out)
        meta = read_metadata(str(dest))
        title = meta.get("title") or Path(name).stem
        artist = meta.get("artist")
        album = meta.get("album")
        duration = meta.get("duration") or 0
        conn = get_conn()
        cur = conn.execute(
            """INSERT OR IGNORE INTO tracks (path, filename, title, artist, album, duration, analysis_status)
               VALUES (?, ?, ?, ?, ?, ?, 'pending')""",
            (str(dest), name, title, artist, album, duration),
        )
        conn.commit()
        track_id = cur.lastrowid
        if not track_id:
            row = conn.execute("SELECT id FROM tracks WHERE path=?", (str(dest),)).fetchone()
            track_id = row["id"] if row else None
        conn.close()
        if track_id:
            background.add_task(_analyze_and_store, track_id, str(dest))
            created.append(track_id)
    return {"ok": True, "track_ids": created, "count": len(created)}


@app.get("/api/tracks/{track_id}")
def get_track(track_id: int):
    return get_track_or_404(track_id)


@app.post("/api/tracks/{track_id}/analyze")
def reanalyze_track(track_id: int, background: BackgroundTasks):
    track = get_track_or_404(track_id)
    conn = get_conn()
    conn.execute("UPDATE tracks SET analysis_status='pending', analysis_error=NULL WHERE id=?", (track_id,))
    conn.commit()
    conn.close()
    background.add_task(_analyze_and_store, track_id, track["path"])
    return {"ok": True}


@app.patch("/api/tracks/{track_id}")
def update_track(track_id: int, payload: dict[str, Any]):
    get_track_or_404(track_id)
    allowed = {"title", "artist", "album", "bpm", "musical_key", "camelot"}
    updates = {k: v for k, v in payload.items() if k in allowed}
    if not updates:
        return get_track_or_404(track_id)
    sets = ", ".join([f"{k}=?" for k in updates.keys()])
    vals = list(updates.values()) + [track_id]
    conn = get_conn()
    conn.execute(f"UPDATE tracks SET {sets} WHERE id=?", vals)
    conn.commit()
    conn.close()
    return get_track_or_404(track_id)


@app.delete("/api/tracks/{track_id}")
def delete_track(track_id: int):
    conn = get_conn()
    row = conn.execute("SELECT path FROM tracks WHERE id=?", (track_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(404, "Track not found")
    conn.execute("DELETE FROM tracks WHERE id=?", (track_id,))
    conn.commit()
    conn.close()
    # do not delete source file by default (safe)
    return {"ok": True}


@app.post("/api/tracks/{track_id}/cues")
def add_cue(track_id: int, payload: dict[str, Any]):
    get_track_or_404(track_id)
    name = payload.get("name") or "Cue"
    time = float(payload.get("time", 0))
    color = payload.get("color") or "#4CC9FF"
    kind = payload.get("kind") or "cue"
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO cues (track_id, name, time, color, source, kind) VALUES (?,?,?,?, 'manual', ?)",
        (track_id, name, time, color, kind),
    )
    conn.commit()
    cue_id = cur.lastrowid
    row = conn.execute("SELECT * FROM cues WHERE id=?", (cue_id,)).fetchone()
    conn.close()
    return dict(row)


@app.put("/api/cues/{cue_id}")
def update_cue(cue_id: int, payload: dict[str, Any]):
    conn = get_conn()
    row = conn.execute("SELECT * FROM cues WHERE id=?", (cue_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(404, "Cue not found")
    name = payload.get("name", row["name"])
    time = float(payload.get("time", row["time"]))
    color = payload.get("color", row["color"])
    kind = payload.get("kind", row["kind"])
    conn.execute("UPDATE cues SET name=?, time=?, color=?, kind=?, source='manual' WHERE id=?",
                 (name, time, color, kind, cue_id))
    conn.commit()
    row2 = conn.execute("SELECT * FROM cues WHERE id=?", (cue_id,)).fetchone()
    conn.close()
    return dict(row2)


@app.delete("/api/cues/{cue_id}")
def delete_cue(cue_id: int):
    conn = get_conn()
    conn.execute("DELETE FROM cues WHERE id=?", (cue_id,))
    conn.commit()
    conn.close()
    return {"ok": True}


@app.get("/api/tracks/{track_id}/audio")
def stream_audio(track_id: int):
    track = get_track_or_404(track_id)
    path = track["path"]
    if not os.path.exists(path):
        raise HTTPException(404, "Audio file missing")
    return FileResponse(path, filename=track["filename"])


# ---------- Setlists ----------

@app.get("/api/setlists")
def list_setlists():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM setlists ORDER BY id DESC").fetchall()
    out = []
    for r in rows:
        count = conn.execute("SELECT COUNT(*) c FROM setlist_items WHERE setlist_id=?", (r["id"],)).fetchone()["c"]
        d = dict(r); d["track_count"] = count
        out.append(d)
    conn.close()
    return {"setlists": out}


@app.post("/api/setlists")
def create_setlist(payload: dict[str, Any]):
    name = payload.get("name") or "My Setlist"
    mode = payload.get("mode") or "auto"
    conn = get_conn()
    cur = conn.execute("INSERT INTO setlists (name, mode) VALUES (?, ?)", (name, mode))
    conn.commit()
    sid = cur.lastrowid
    row = conn.execute("SELECT * FROM setlists WHERE id=?", (sid,)).fetchone()
    conn.close()
    return dict(row)


def _get_setlist_full(setlist_id: int):
    conn = get_conn()
    sl = conn.execute("SELECT * FROM setlists WHERE id=?", (setlist_id,)).fetchone()
    if not sl:
        conn.close()
        raise HTTPException(404, "Setlist not found")
    rows = conn.execute(
        """SELECT si.id as item_id, si.position, si.locked, t.* FROM setlist_items si
           JOIN tracks t ON t.id = si.track_id WHERE si.setlist_id=? ORDER BY si.position""",
        (setlist_id,),
    ).fetchall()
    items = []
    for r in rows:
        t = row_to_track(r)
        cues = conn.execute("SELECT * FROM cues WHERE track_id=? ORDER BY time", (t["id"],)).fetchall()
        t["cues"] = [dict(c) for c in cues]
        items.append({"item_id": r["item_id"], "position": r["position"], "locked": bool(r["locked"]), "track": t})
    conn.close()
    # attach transition scores
    for i in range(len(items) - 1):
        items[i]["transition_to_next"] = transition_score(items[i]["track"], items[i+1]["track"])
    return {"setlist": dict(sl), "items": items}


@app.get("/api/setlists/{setlist_id}")
def get_setlist(setlist_id: int):
    return _get_setlist_full(setlist_id)


@app.put("/api/setlists/{setlist_id}/items")
def set_setlist_items(setlist_id: int, payload: dict[str, Any]):
    track_ids = payload.get("track_ids", [])
    conn = get_conn()
    sl = conn.execute("SELECT id FROM setlists WHERE id=?", (setlist_id,)).fetchone()
    if not sl:
        conn.close()
        raise HTTPException(404, "Setlist not found")
    conn.execute("DELETE FROM setlist_items WHERE setlist_id=?", (setlist_id,))
    for pos, tid in enumerate(track_ids):
        conn.execute("INSERT INTO setlist_items (setlist_id, track_id, position) VALUES (?,?,?)", (setlist_id, int(tid), pos))
    conn.commit()
    conn.close()
    return _get_setlist_full(setlist_id)


@app.post("/api/setlists/{setlist_id}/generate")
def generate_setlist(setlist_id: int, payload: dict[str, Any] = None):
    payload = payload or {}
    mode = payload.get("mode") or "warmup_peak_cooldown"
    track_ids = payload.get("track_ids")  # optional subset
    conn = get_conn()
    sl = conn.execute("SELECT id FROM setlists WHERE id=?", (setlist_id,)).fetchone()
    if not sl:
        conn.close(); raise HTTPException(404, "Setlist not found")
    if track_ids:
        qmarks = ",".join(["?"] * len(track_ids))
        rows = conn.execute(f"SELECT * FROM tracks WHERE id IN ({qmarks})", [int(x) for x in track_ids]).fetchall()
    else:
        rows = conn.execute("SELECT * FROM tracks").fetchall()
    tracks = [row_to_track(r) for r in rows]
    conn.close()
    ordered_ids = generate_auto_setlist(tracks, mode=mode)
    return set_setlist_items(setlist_id, {"track_ids": ordered_ids})


@app.post("/api/setlists/{setlist_id}/perfect-order")
def perfect_order(setlist_id: int, payload: dict[str, Any] = None):
    """Compute the best possible order using beam search + 2-opt polish."""
    payload = payload or {}
    mode = payload.get("mode") or "warmup_peak_cooldown"
    conn = get_conn()
    sl = conn.execute("SELECT id FROM setlists WHERE id=?", (setlist_id,)).fetchone()
    if not sl:
        conn.close(); raise HTTPException(404, "Setlist not found")
    locked = []
    if payload.get("respect_locks"):
        rows = conn.execute("SELECT track_id FROM setlist_items WHERE setlist_id=? AND locked=1 ORDER BY position", (setlist_id,)).fetchall()
        locked = [r["track_id"] for r in rows]
    if payload.get("track_ids"):
        qmarks = ",".join(["?"] * len(payload["track_ids"]))
        rows = conn.execute(f"SELECT * FROM tracks WHERE id IN ({qmarks})", [int(x) for x in payload["track_ids"]]).fetchall()
    else:
        rows = conn.execute("SELECT * FROM tracks").fetchall()
    conn.close()
    result = find_perfect_order([row_to_track(r) for r in rows], mode=mode, locked=locked)
    return result


@app.get("/api/transitions/preview")
def transition_audio_preview(from_id: int, to_id: int):
    a = get_track_or_404(from_id)
    b = get_track_or_404(to_id)
    plan = build_transition_plan(a, b)
    out = generate_transition_preview(a, b, plan)
    return FileResponse(str(out), filename=out.name, media_type="audio/wav")


@app.delete("/api/setlists/{setlist_id}")
def delete_setlist(setlist_id: int):
    conn = get_conn()
    conn.execute("DELETE FROM setlists WHERE id=?", (setlist_id,))
    conn.commit()
    conn.close()
    return {"ok": True}


# ---------- Transitions ----------

@app.get("/api/transitions")
def transition_plan(from_id: int, to_id: int):
    a = get_track_or_404(from_id)
    b = get_track_or_404(to_id)
    return build_transition_plan(a, b)


# ---------- Export ----------

@app.post("/api/setlists/{setlist_id}/export")
def export_setlist(setlist_id: int, payload: dict[str, Any]):
    targets = payload.get("targets") or ["json"]
    data = _get_setlist_full(setlist_id)
    sl = data["setlist"]
    items = data["items"]
    # build transitions
    transitions = []
    for i in range(len(items) - 1):
        transitions.append(build_transition_plan(items[i]["track"], items[i+1]["track"]))

    results = {}
    files = []
    base = f"deckprep_setlist_{setlist_id}"
    for t in targets:
        t = str(t).lower()
        if t == "json":
            name = base + ".json"; path = EXPORT_DIR / name
            path.write_text(export_json(sl, items, transitions), encoding="utf-8"); files.append(name)
        elif t == "csv":
            name = base + ".csv"; path = EXPORT_DIR / name
            path.write_text(export_csv(items), encoding="utf-8"); files.append(name)
        elif t == "m3u8":
            name = base + ".m3u8"; path = EXPORT_DIR / name
            path.write_text(export_m3u8(items), encoding="utf-8"); files.append(name)
        elif t == "rekordbox":
            name = base + "_rekordbox.xml"; path = EXPORT_DIR / name
            path.write_text(export_rekordbox_xml(items), encoding="utf-8"); files.append(name)
        elif t == "mixxx":
            name = base + "_mixxx.csv"; path = EXPORT_DIR / name
            path.write_text(export_mixxx_csv(items), encoding="utf-8"); files.append(name)
        elif t == "serato":
            name = base + "_serato_cues.csv"; path = EXPORT_DIR / name
            path.write_text(export_generic_dj_csv(items, "Serato"), encoding="utf-8"); files.append(name)
        elif t == "virtualdj":
            name = base + "_virtualdj_cues.csv"; path = EXPORT_DIR / name
            path.write_text(export_generic_dj_csv(items, "VirtualDJ"), encoding="utf-8"); files.append(name)
        elif t == "pdf":
            name = base + ".pdf"; path = EXPORT_DIR / name
            export_pdf(sl, items, transitions, str(path)); files.append(name)

    return {"ok": True, "files": files, "download_base": "/api/exports/"}


@app.get("/api/exports/{name}")
def download_export(name: str):
    # safe name
    safe = Path(name).name
    path = EXPORT_DIR / safe
    if not path.exists():
        raise HTTPException(404, "Export not found")
    return FileResponse(str(path), filename=safe)


# ---------- Continuous club mixes ----------


@app.post("/api/setlists/{setlist_id}/club-mix")
def create_club_mix(setlist_id: int, max_tracks: int | None = None):
    """Render the whole setlist as one beat-locked, multi-deck club mix."""
    conn = get_conn()
    try:
        if not conn.execute("SELECT 1 FROM setlists WHERE id=?", (setlist_id,)).fetchone():
            raise HTTPException(404, "Setlist not found")
    finally:
        conn.close()
    try:
        return render_club_mix(setlist_id, max_tracks=max_tracks)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/club-mixes/{name}")
def download_club_mix(name: str):
    safe = Path(name).name
    path = MIX_DIR / safe
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "Club mix not found")
    media_type = "application/json" if safe.endswith(".json") else "audio/wav"
    return FileResponse(str(path), filename=safe, media_type=media_type)


# ---------- Settings ----------

DEFAULT_SETTINGS = {
    "language": "en",
    "theme": "dark",
    "analysisAccuracy": "balanced",  # fast/balanced/accurate
    "bpmRangeMin": 70,
    "bpmRangeMax": 180,
    "keyNotation": "camelot_and_classic",
    "autoAnalyzeOnImport": True,
    "defaultEnergyCurve": "warmup_peak_cooldown",
    "bpmTolerance": 6,
    "allowHalfDoubleBpm": True,
    "harmonicStrictness": "balanced",
    "transitionStyle": "smooth",
    "blendBars": 16,
    "showBeginnerTips": True,
    "animationSpeed": 1.0,
    "reduceMotion": False,
    "exportBackup": True,
    "pdfPaperSize": "A4",
    "pdfIncludeStoryboard": True,
}


@app.get("/api/settings")
def get_settings():
    conn = get_conn()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    conn.close()
    out = dict(DEFAULT_SETTINGS)
    for r in rows:
        try:
            out[r["key"]] = json.loads(r["value"])
        except Exception:
            out[r["key"]] = r["value"]
    return out


@app.put("/api/settings")
def put_settings(payload: dict[str, Any]):
    conn = get_conn()
    for k, v in payload.items():
        conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, json.dumps(v)))
    conn.commit()
    conn.close()
    return get_settings()

# ---------- Static frontend (Docker/production) ----------

STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "static"
if STATIC_DIR.is_dir():
    from fastapi.staticfiles import StaticFiles
    app.mount("/assets", StaticFiles(directory=str(STATIC_DIR / "assets")), name="assets")

    @app.get("/")
    def index():
        return FileResponse(str(STATIC_DIR / "index.html"))

    @app.get("/favicon.svg")
    def favicon():
        return FileResponse(str(STATIC_DIR / "favicon.svg"))
