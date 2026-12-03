#!/usr/bin/env bash
set -euo pipefail

# Syncs better.posture cleanly (without symlinks, per omarchy plugin validate)
# into ~/.config/omarchy/plugins/better.posture and reloads the shell plugin registry.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TARGET_DIR="$HOME/.config/omarchy/plugins/better.posture"

if [[ -d "$TARGET_DIR" && "$TARGET_DIR" -ef "$REPO_DIR" ]]; then  # same dir (also via a bind mount)
  # The checkout is the installed plugin: nothing to copy (a sync would
  # delete its Windows build outputs); validate and reload only.
  omarchy plugin validate "$TARGET_DIR"
  omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true
  echo "better.posture is used in place at $TARGET_DIR"
  exit 0
fi

# Stage the filtered tree (no git data, caches or Windows build outputs such
# as a venv's symlinks) and validate that, before touching the installed copy.
# Private parent; the child gets normal plugin-dir permissions for rsync -a.
STAGE_PARENT="$(mktemp -d)"
trap 'rm -rf "$STAGE_PARENT"' EXIT
STAGE_DIR="$STAGE_PARENT/better.posture"
mkdir -m 755 "$STAGE_DIR"
tar -C "$REPO_DIR" --exclude='.git' --exclude='__pycache__' --exclude='.pytest_cache' \
  --exclude='./windows/build' --exclude='./windows/dist' --exclude='./windows/.venv' -cf - . | tar -C "$STAGE_DIR" -xf -
omarchy plugin validate "$STAGE_DIR"

mkdir -p "$TARGET_DIR"
if command -v rsync >/dev/null 2>&1; then
  # The install dir is a sync target (an in-place checkout exits above): it
  # ends up exactly like the validated stage, except an installed checkout's
  # .git, which --exclude also protects from --delete.
  rsync -a --delete --exclude '.git' "$STAGE_DIR/" "$TARGET_DIR/"
else
  rm -rf "$TARGET_DIR"
  mkdir -p "$TARGET_DIR"
  tar -C "$STAGE_DIR" -cf - . | tar -C "$TARGET_DIR" -xf -
fi

omarchy plugin validate "$TARGET_DIR"
omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true

echo "Synced better.posture -> $TARGET_DIR"
echo "If not enabled yet, run: omarchy plugin enable better.posture --section right"
