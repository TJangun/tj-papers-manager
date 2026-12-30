#!/usr/bin/env bash
#
# Snapshot the paper database (and optionally the PDFs) into
# storage/backups/<timestamp>/.
#
# The database is copied with SQLite's online backup API, so the snapshot is
# consistent even while the app is running and writing. Every snapshot is then
# VERIFIED: PRAGMA integrity_check plus a per-table row count compared against the
# live database. The script exits non-zero if any check fails, so a successful run
# is evidence, not optimism.
#
# Nothing is ever deleted or rotated — old snapshots stay until you remove them.
#
# Usage:
#   scripts/backup_db.sh              # database + config.json
#   scripts/backup_db.sh --with-pdfs  # also copy storage/pdfs (adds ~255 MB)
set -euo pipefail

cd "$(dirname "$0")/.."

WITH_PDFS=0
if [ "${1:-}" = "--with-pdfs" ]; then
    WITH_PDFS=1
fi

DB=storage/papers.db
CFG=storage/config.json
STAMP=$(date +%Y%m%d-%H%M%S)
DEST="storage/backups/$STAMP"

if [ ! -f "$DB" ]; then
    echo "no database at $DB" >&2
    exit 1
fi

mkdir -p "$DEST"
echo "snapshot  -> $DEST"

# Consistent online backup; VACUUM INTO is the fallback for older sqlite3 builds.
sqlite3 "file:$DB?mode=ro" ".backup '$DEST/papers.db'" 2>/dev/null \
    || sqlite3 "file:$DB?mode=ro" "VACUUM INTO '$DEST/papers.db'"

if [ -f "$CFG" ]; then
    cp "$CFG" "$DEST/config.json"
fi

if [ "$WITH_PDFS" = 1 ] && [ -d storage/pdfs ]; then
    cp -R storage/pdfs "$DEST/pdfs"
    echo "pdfs      : $(ls "$DEST/pdfs" | wc -l | tr -d ' ') files"
fi

integrity=$(sqlite3 "file:$DEST/papers.db?mode=ro" 'PRAGMA integrity_check;')
echo "integrity : $integrity"
if [ "$integrity" != "ok" ]; then
    echo "integrity_check FAILED — snapshot is not usable" >&2
    exit 1
fi

fail=0
for t in papers paper_sections pdf_annotations tracking_tasks \
         chat_sessions chat_messages notes citations; do
    live=$(sqlite3 "file:$DB?mode=ro" "SELECT COUNT(*) FROM $t;")
    snap=$(sqlite3 "file:$DEST/papers.db?mode=ro" "SELECT COUNT(*) FROM $t;")
    if [ "$live" != "$snap" ]; then
        echo "MISMATCH  $t: live=$live snapshot=$snap" >&2
        fail=1
    fi
done

if [ "$fail" != 0 ]; then
    echo "row counts do not match — snapshot is NOT trustworthy" >&2
    exit 1
fi

echo "row counts: all 8 tables match the live database"
du -sh "$DEST" | awk '{print "size      : " $1}'
echo "snapshot VERIFIED ok"
