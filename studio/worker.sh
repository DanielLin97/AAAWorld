#!/bin/sh
set -eu
mkdir -p "$CODEX_HOME"
exec python -m generation "$@"
