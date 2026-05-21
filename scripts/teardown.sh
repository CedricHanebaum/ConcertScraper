#!/usr/bin/env bash
# teardown.sh — Revert everything setup.sh installed so setup can be retried cleanly.
#
# Usage:
#   bash scripts/teardown.sh                  # remove venv + stop managed Ollama process
#   bash scripts/teardown.sh --remove-model   # also delete the Ollama model
#   bash scripts/teardown.sh --full           # also uninstall Ollama binary (system-wide)
#
# Flags can be combined:  --remove-model --full
# This script is idempotent: safe to run even if setup never completed.

set -uo pipefail   # no -e: we keep going even if individual steps fail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
VENV_DIR="$PROJECT_ROOT/.venv"
OLLAMA_MODEL="llama3.2:1b"
OLLAMA_PID_FILE="/tmp/concertscraper_ollama.pid"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log()  { echo -e "${GREEN}[teardown]${NC} $*"; }
warn() { echo -e "${YELLOW}[teardown]${NC} $*"; }

REMOVE_MODEL=false
UNINSTALL_OLLAMA=false

for arg in "$@"; do
    case "$arg" in
        --remove-model)   REMOVE_MODEL=true ;;
        --full)           UNINSTALL_OLLAMA=true; REMOVE_MODEL=true ;;
        *) warn "Unknown flag: $arg (ignored)" ;;
    esac
done

# ── 1. Stop any Ollama process we started ─────────────────────────────────────
if [ -f "$OLLAMA_PID_FILE" ]; then
    OLLAMA_PID=$(cat "$OLLAMA_PID_FILE")
    if kill -0 "$OLLAMA_PID" 2>/dev/null; then
        log "Stopping managed Ollama process (PID $OLLAMA_PID) ..."
        kill "$OLLAMA_PID" 2>/dev/null || warn "Could not kill PID $OLLAMA_PID (may have already exited)"
        sleep 1
    else
        warn "PID $OLLAMA_PID from pid file is no longer running"
    fi
    rm -f "$OLLAMA_PID_FILE"
    log "Removed pid file"
else
    log "No managed Ollama pid file found (skipping process stop)"
fi

# ── 2. Remove virtual environment ─────────────────────────────────────────────
if [ -d "$VENV_DIR" ]; then
    log "Removing virtual environment at $VENV_DIR ..."
    rm -rf "$VENV_DIR"
    log "Virtual environment removed"
else
    log "No virtual environment found at $VENV_DIR (skipping)"
fi

# ── 3. Optionally remove the Ollama model ────────────────────────────────────
if $REMOVE_MODEL; then
    if command -v ollama &>/dev/null; then
        log "Removing Ollama model $OLLAMA_MODEL ..."
        # Model removal only works if Ollama service is running
        if curl -sf http://localhost:11434/api/tags &>/dev/null; then
            ollama rm "$OLLAMA_MODEL" 2>/dev/null && log "Model removed" || warn "Model not found or already removed"
        else
            warn "Ollama service not running — cannot remove model (start Ollama and run: ollama rm $OLLAMA_MODEL)"
        fi
    else
        warn "Ollama not installed — no model to remove"
    fi
fi

# ── 4. Optionally uninstall Ollama ────────────────────────────────────────────
if $UNINSTALL_OLLAMA; then
    if command -v ollama &>/dev/null; then
        log "Uninstalling Ollama (system-wide) ..."
        # Stop systemd service if running
        if systemctl is-active --quiet ollama 2>/dev/null; then
            sudo systemctl stop ollama 2>/dev/null || warn "Could not stop ollama systemd service"
            sudo systemctl disable ollama 2>/dev/null || true
        fi
        sudo rm -f /usr/local/bin/ollama
        sudo rm -f /etc/systemd/system/ollama.service
        sudo systemctl daemon-reload 2>/dev/null || true
        sudo rm -rf /usr/share/ollama 2>/dev/null || true
        log "Ollama uninstalled"
    else
        log "Ollama not installed — nothing to uninstall"
    fi
fi

log "Teardown complete. Project is in a clean state for retry."
