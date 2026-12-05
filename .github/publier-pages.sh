#!/bin/bash
# Publie le site (code + data/) sur la branche gh-pages, une seule version gardée. Utilisé par GitHub Actions.
# Usage : bash .github/publier-pages.sh <jeton> <propriétaire/dépôt>
set -euo pipefail
TOKEN="$1"; REPO="$2"
n=$(ls data/*.json 2>/dev/null | wc -l | tr -d ' ')
[ "$n" -gt 0 ] || { echo "Pas de données : rien publié"; exit 0; }
OUT=$(mktemp -d)
rsync -a --exclude '.git' --exclude '.github' --exclude '*.py' --exclude '*.sh' --exclude 'README.md' --exclude '__pycache__' --exclude '.gitignore' ./ "$OUT"/
touch "$OUT/.nojekyll"
cd "$OUT"
git init -q -b gh-pages
git -c user.name=Klap -c user.email=klap-bot@users.noreply.github.com add -A
git -c user.name=Klap -c user.email=klap-bot@users.noreply.github.com commit -qm "Séances du $(date '+%d/%m/%Y %Hh%M')"
git push -q -f "https://x-access-token:${TOKEN}@github.com/${REPO}.git" gh-pages
echo "publié $(date '+%d/%m %Hh%M')"
