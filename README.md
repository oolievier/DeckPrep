# DeckPrep

DeckPrep is a local-first DJ preparation tool. Import your audio files, analyze them, build setlists, get cue and transition suggestions, and export your prep to DJ software or a printable PDF.

## Features (MVP)
- Import audio: `mp3`, `wav`, `flac`, `aiff`, `aif`, `ogg`, `m4a`
- Audio analysis: BPM, beat grid, key/Camelot, energy curve, structure segments
- Auto cue suggestions (intro, mix in, drop, mix out) with editable waveform markers
- Setlist builder: auto mode (energy curve + harmonic/BPM scoring) and flexible manual drag-and-drop
- Transition suggestions with a visual DJ deck animation showing what to do
- Export: JSON, CSV, M3U8, Rekordbox XML, Mixxx CSV, Serato/VirtualDJ CSV, printable PDF

## Tech
- Frontend: React + TypeScript + Vite (custom UI, no templates)
- Backend: Python + FastAPI + SQLite
- Analysis: librosa, numpy/scipy, mutagen, ffmpeg

## Local setup

### Prerequisites
- Python 3.11+
- Node.js 20+
- `ffmpeg` installed and on PATH

### 1. Backend
```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### 2. Frontend
```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 (frontend proxies `/api` to backend).

## Notes
- DeckPrep is local-first: your audio stays on your machine.
- Analysis is heuristic/assisted; confidence scores and manual editing are provided.
- Export/write-back to DJ software is opt-in and should be used with backups.
- No UI templates were used; the interface is built from scratch.

## License
MIT (see `LICENSE`). Verify third-party dependency licenses before redistribution.
