#!/usr/bin/env bash
set -euo pipefail

# Syncs better.posture cleanly (without symlinks, per omarchy plugin validate)
# into ~/.config/omarchy/plugins/better.posture and reloads the shell plugin registry.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TARGET_DIR="$HOME/.config/omarchy/plugins/better.posture"

omarchy plugin validate "$REPO_DIR"

mkdir -p "$TARGET_DIR"
if command -v rsync >/dev/null 2>&1; then
  rsync -a --delete \
    --exclude '.git' \
    --exclude '__pycache__' \
    --exclude '.pytest_cache' \
    "$REPO_DIR/" "$TARGET_DIR/"
else
  rm -rf "$TARGET_DIR"
  mkdir -p "$TARGET_DIR"
  tar -C "$REPO_DIR" --exclude='.git' --exclude='__pycache__' --exclude='.pytest_cache' -cf - . | tar -C "$TARGET_DIR" -xf -
fi

omarchy plugin validate "$TARGET_DIR"
omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true

echo "Synced better.posture -> $TARGET_DIR"
echo "If not enabled yet, run: omarchy plugin enable better.posture --section right"
