#!/usr/bin/env bash
# run_tests.sh — corre las pruebas del agente sin acordarse de rutas.
#
# Busca el venv compartido de quant-projects y si no lo hay usa el
# python3 del sistema (que debe tener pytest y google-adk). Acepta
# argumentos extra que se le pasan a pytest.
set -euo pipefail
cd "$(dirname "$0")"

# /tmp es un tmpfs de 512 MB casi lleno (dic 2026): pytest escribe sus
# temporales ahí por defecto (tmp_path) y falla con "No space left on
# device". Se redirigen a un directorio del repo (ignorado por Git).
export TMPDIR="${TMPDIR:-$PWD/.pytest-tmp}"
mkdir -p "$TMPDIR"

if [[ -x ../quant-projects/.venv/bin/python ]]; then
    PY="../quant-projects/.venv/bin/python"
elif [[ -x .venv/bin/python ]]; then
    PY=".venv/bin/python"
else
    PY="python3"
fi

exec "$PY" -m pytest tests -q "$@"
