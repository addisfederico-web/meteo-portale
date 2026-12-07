#!/usr/bin/env bash
# Pubblica i file di una cartella sul branch "dati" mantenendo gli altri file già presenti
# (le previsioni ICON-2I ed ECMWF sono prodotte da workflow diversi).
# Il branch contiene un solo commit: nessuno storico, il repository non cresce.
set -euo pipefail
uscita="$1"
messaggio="$2"
pub="$(mktemp -d)"
if git fetch -q --depth 1 origin dati 2>/dev/null; then
  git archive origin/dati | tar -x -C "$pub"
fi
cp -r "$uscita"/. "$pub"/
cp README_DATI.md "$pub/README.md"
cd "$pub"
git init -q -b dati
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -A
git commit -q -m "$messaggio"
git push -q -f "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" dati
