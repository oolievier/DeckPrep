# Contributing to DeckPrep

Thanks for helping make DeckPrep better.

## Development setup
- Backend: Python 3.12 recommended (librosa/numba compatibility), `uv` or pip/venv
- Frontend: Node.js 20+
- `ffmpeg` must be installed for audio decoding

Quick start: `./scripts/run-dev.sh` (installs deps and starts both servers).

## Code style
- Python: PEP8, type hints where practical
- TypeScript: strict mode (tsc -b must pass)

## Pull requests
- Keep changes focused and describe the user-visible effect
- Add tests for analysis/export logic when changing those areas
- Do not commit local audio files, DB files, or export artifacts (see .gitignore)

## Safety
- Never write directly to DJ software library databases by default
- Exports must be opt-in and non-destructive; warn about backups
