#!/usr/bin/env bash
# load:  bring back the last published data.   push: publish site + data as one commit, so history never grows.
set -e
URL="https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
if [ "$1" = load ]; then
  if git clone -q --depth 1 -b gh-pages "$URL" /tmp/prev; then
    mkdir -p state docs/data
    cp -r /tmp/prev/state/. state/ 2>/dev/null || true
    cp -r /tmp/prev/data/. docs/data/ 2>/dev/null || true
  fi
else
  for f in docs/*.js; do node --check "$f"; done          # stop here if a page script is broken
  rm -rf /tmp/site && cp -r docs /tmp/site && cp -r state /tmp/site/state 2>/dev/null || true
  touch /tmp/site/.nojekyll
  cd /tmp/site && git init -qb gh-pages
  git config user.name "github-actions[bot]" && git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
  git add -A && git commit -qm "Site $(TZ=Asia/Kolkata date '+%d %b %Y, %H:%M IST')" && git push -qf "$URL" gh-pages
  du -sh .
fi
