#!/bin/bash
# Put the committed app live at https://www.monperrus.net/martin/superapp/ and check it. github.io follows a push by itself.
set -euo pipefail
cd "$(dirname "$0")"
files=(index.html manifest.webmanifest service-worker.js icons/icon.svg miniapps/breath/index.html)
git diff --quiet HEAD -- "${files[@]}" || { echo "Commit first: the live app must be a version of the repository." >&2; exit 1; }
git archive HEAD "${files[@]}" | ssh rootmab 'umask 022; tar x --no-same-owner --no-same-permissions -C /home/monperrus.net/www/martin/superapp'
for file in "${files[@]}"; do
  curl -fsS -m 30 "https://www.monperrus.net/martin/superapp/$file" | cmp - "$file"
done
