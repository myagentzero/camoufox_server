#!/usr/bin/env bash
#
# Start the Camoufox Browser Server.
#
# Usage:
#   ./start_server.sh                  # headless on port 8787
#   ./start_server.sh --no-headless    # visible browser window
#   ./start_server.sh --port 9000      # custom port
#
# First-time setup (creates venv and installs deps):
#   ./start_server.sh --setup

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="${SCRIPT_DIR}/.venv"
PYTHON="${VENV_DIR}/bin/python"
PIP="${VENV_DIR}/bin/pip"

setup() {
    echo "=== Setting up Camoufox Browser Server ==="

    if [[ ! -d "$VENV_DIR" ]]; then
        echo "Creating virtual environment ..."
        python3 -m venv "$VENV_DIR"
    fi

    echo "Installing dependencies ..."
    "$PIP" install --upgrade pip -q
    "$PIP" install -r "${SCRIPT_DIR}/requirements.txt" -q

    echo "Installing Playwright browsers ..."
    "$PYTHON" -m playwright install firefox

    echo "Downloading Camoufox binary ..."
    "$PYTHON" -c "from camoufox.pkgman import launch_path; launch_path()"

    echo ""
    echo "Setup complete. Run ./start_server.sh to start."
}

if [[ "${1:-}" == "--setup" ]]; then
    setup
    exit 0
fi

if [[ ! -x "$PYTHON" ]]; then
    echo "Virtual environment not found at ${VENV_DIR}."
    echo "Run './start_server.sh --setup' first."
    exit 1
fi

exec "$PYTHON" "${SCRIPT_DIR}/server.py" "$@"
