#!/usr/bin/env bash

set -Eeuo pipefail

# Create (or update) the Python virtual environment for the host client.
# Run as your normal user, not root.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
VENV_DIR="$PROJECT_DIR/.venv"

if [ "$EUID" -eq 0 ]; then
    echo "Do not run this script as root; run it as the user who runs stt-client."
    exit 1
fi

if [ ! -x "$VENV_DIR/bin/python" ]; then
    echo "Creating virtual environment in $VENV_DIR..."
    python3 -m venv "$VENV_DIR"
fi

echo "Installing client dependencies..."
"$VENV_DIR/bin/python" -m pip install --quiet --upgrade pip
"$VENV_DIR/bin/python" -m pip install --quiet --upgrade -r "$PROJECT_DIR/requirements-client.txt"

echo "Client virtual environment ready: $VENV_DIR"
