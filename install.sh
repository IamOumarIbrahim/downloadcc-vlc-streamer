#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[1/3] Installing Python dependencies..."
python3 -m pip install -r "$REPO_DIR/requirements.txt"

if command -v cargo >/dev/null 2>&1; then
    echo "[2/3] Building Rust speed accelerator (downloadcc-accel)..."
    (cd "$REPO_DIR/rust_accel" && cargo build --release)
else
    echo "[2/3] Rust/Cargo not found — skipping optional Rust accelerator (Python fallback will be used)."
fi

echo "[3/3] Done! Launch the GUI with:"
echo "  python3 \"$REPO_DIR/downloadcc_gui.py\""
