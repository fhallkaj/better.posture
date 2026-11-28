#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "==> 1. Validating Omarchy plugin manifest & structure"
omarchy plugin validate "$REPO_DIR"

echo "==> 2. Checking bundled ONNX model checksum"
EXPECTED_SHA="f89aa8be6613060616d1e97cd54360503d6949a0d4022535f31173099d803753"
ACTUAL_SHA="$(sha256sum "$REPO_DIR/models/movenet_singlepose_thunder_quantized.onnx" | awk '{print $1}')"
if [[ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]]; then
  echo "Checksum mismatch! expected=$EXPECTED_SHA actual=$ACTUAL_SHA" >&2
  exit 1
fi
echo "Model checksum OK ($ACTUAL_SHA)"

echo "==> 3. Running Python posture math & worker unit tests"
python3 -m unittest discover -s "$REPO_DIR/worker/tests" -p "test_*.py" -v

echo "==> 4. Running PostureModel.js state machine tests"
node "$REPO_DIR/worker/tests/test_posture_model.mjs"

echo "==> All checks passed!"
