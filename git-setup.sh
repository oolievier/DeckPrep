#!/usr/bin/env bash
set -euo pipefail
# Run from repo root after creating an empty GitHub repo named DeckPrep
# Usage: ./git-setup.sh https://github.com/<user>/DeckPrep.git
REMOTE="${1:-}"
if [ -z "$REMOTE" ]; then
  echo "Usage: ./git-setup.sh https://github.com/<user>/DeckPrep.git"
  exit 1
fi
git remote remove origin 2>/dev/null || true
git remote add origin "$REMOTE"
git add .
git commit -m "Initial DeckPrep implementation" || true
git push -u origin main
