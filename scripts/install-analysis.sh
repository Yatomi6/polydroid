#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
uv venv --allow-existing --python 3.12 tools/analysis
uv pip install --python tools/analysis/bin/python androguard==4.1.3 pillow opencv-python-headless
