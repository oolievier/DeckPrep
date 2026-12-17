# DeckPrep

DeckPrep is a local-first DJ preparation tool. Import your audio files, analyze them, build setlists, get cue and transition suggestions, and export your prep to DJ software or a printable PDF.

## Features (MVP)
- Import audio: `mp3`, `wav`, `flac`, `aiff`, `aif`, `ogg`, `m4a`
- Audio analysis: BPM, beat grid, key/Camelot, energy curve, structure segments
- Auto cue suggestions (intro, mix in, drop, mix out) with editable waveform markers
- Setlist builder: auto mode (energy curve + harmonic/BPM scoring) and flexible manual drag-and-drop
- Transition suggestions with a visual DJ deck animation showing what to do
- Continuous club mix renderer: phrase-long blends, beat-locked tempo, bass swaps, EQ sweeps and 3-deck overlaps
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

## Web deployment (free)
The Vite frontend is deployed on Vercel (linked to this GitHub repo, root directory `frontend`):
`https://deckprep-theta.vercel.app`

Vercel hosts the **interface only** — the Python backend (audio decoding, BPM/key analysis, PDF export) runs on your own machine, so the hosting stays free and your audio never leaves your computer.

To upload and analyze on the Vercel page:

1. Start the local backend once:
   ```bash
   cd DeckPrep && ./scripts/run-dev.sh
   ```
   (or just `cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000`)
2. Open `https://deckprep-theta.vercel.app`. It detects the backend at `http://localhost:8000` automatically and shows “Connected to local backend”.
3. Uploads, analysis, cues, setlists, audible previews and exports all work from the Vercel UI.

If the backend is not running, the page shows a connection banner instead of a confusing upload error. You can change the backend address under **Settings → Backend URL** (useful with an HTTPS tunnel when accessing the UI from another device). Browsers allow this local connection from an HTTPS page because `localhost` is treated as a secure origin; the backend sends the CORS and Private-Network headers needed for it.

Alternatively, run everything locally at `http://localhost:5173` with the same `./scripts/run-dev.sh` command.

## Perfect order & audible transition preview
- **Perfect order** uses beam search + 2-opt local optimization across BPM, Camelot/key, energy curve and transition compatibility.
- **Transition Studio** can play an audible WAV preview (real audio excerpts when available, otherwise a BPM/key guide) while the animated mixer shows the crossfader and bass-swap steps.

## Continuous club mix renderer
On the **Setlist** page, use **Club mix renderer**:
- **3-deck preview (4 tracks)** renders a short section so you can hear the flow quickly.
- **Render full set** renders the whole setlist as one continuous, downloadable WAV.

The renderer locks every track to one master beatgrid, aligns cues to detected downbeats, picks phrase lengths based on Camelot compatibility/BPM/energy (24-bar long blends, 16-bar classic blends, 8-bar or quick filtered cuts for clashes), and adds club-style moves:
- RMS loudness matching per deck, phase alignment via onset cross-correlation, and a transparent dry/wet filter sweep so splice points stay seamless
- equal-power crossfades with time-varying low-pass filter sweeps
- LOW/bass cut on the incoming deck, then a mid-blend bass swap
- optional 4-bar **3-deck layer** where the next track enters before the previous one has fully left
- streamed rendering with a small LRU cache so long sets do not load all audio at once

The result panel includes:
- a **DJ deck view** with spinning platters, live waveforms/playheads, crossfader, LOW EQ values, bass-swap meter, the exact 3-deck layer entry and a “Now do this” instruction
- a transition picker and scrubber so you can jump to or scrub any transition in the rendered mix
- the **full generated track list** (order, BPM, key, pitch and playing state) and the **full transition list**

Output and metadata are written locally to `backend/deckprep_data/club_mixes/` and served from `/api/club-mixes/`.
