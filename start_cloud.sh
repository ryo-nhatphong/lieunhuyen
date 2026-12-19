#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
export CINEWEAVE_WORK_DIR="${CINEWEAVE_WORK_DIR:-$PWD/../cineweave-data}"
export CINEWEAVE_EXPORT_DIR="${CINEWEAVE_EXPORT_DIR:-$CINEWEAVE_WORK_DIR/exports}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-2}"
exec "${PYTHON:-python3}" -m uvicorn backend.main:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8102}"
