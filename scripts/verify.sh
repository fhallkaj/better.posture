#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "==> 1. Validating Omarchy plugin manifest & structure"
omarchy plugin validate "$REPO_DIR"

echo "==> 2. Checking bundled ONNX model checksum"
EXPECTED_SHA="1ad4f8d6c2f776a9967db3993c9ca740bc350104f9d37c151dc183fc29a464ad"
ACTUAL_SHA="$(sha256sum "$REPO_DIR/models/movenet_singlepose_lightning.onnx" | awk '{print $1}')"
if [[ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]]; then
  echo "Checksum mismatch! expected=$EXPECTED_SHA actual=$ACTUAL_SHA" >&2
  exit 1
fi
echo "Model checksum OK ($ACTUAL_SHA)"

echo "==> 3. Running Python posture math & worker unit tests"
python3 -m unittest discover -s "$REPO_DIR/worker/tests" -p "test_*.py" -v

echo "==> 4. Running PostureModel.js state machine tests"
node "$REPO_DIR/worker/tests/test_posture_model.mjs"

echo "==> 5. Running Windows app tests (Qt tests skip without PySide6)"
python3 -m unittest discover -s "$REPO_DIR/windows/tests" -t "$REPO_DIR/windows/tests" -v

echo "==> All checks passed!"
