#!/usr/bin/env bash
set +x
set -euo pipefail


# ===========================================================
#                     Project Path & Usage
# ===========================================================
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
  printf '%s\n' 'Create .venv and install requirements.txt.'
  printf '  %-16s %s\n' 'PYTHON_BIN' 'Choose a Python interpreter (3.11 or 3.12 recommended).'
  exit 0
fi


# ===========================================================
#                 Python Interpreter Selection
# ===========================================================
uv_path=$(command -v uv || true)
py_path=$(command -v -- "${PYTHON_BIN:-python3}" || true)
if [[ -n "$py_path" && "$py_path" != /* ]]; then
  py_path="$PWD/$py_path"
fi
if [[ -n "${PYTHON_BIN:-}" || -z "$uv_path" ]]; then
  if [[ -z "$py_path" ]]; then
    printf 'Python interpreter not found: %s\n' "${PYTHON_BIN:-python3}" >&2
    exit 1
  fi
  "$py_path" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Use Python 3.11+ or install uv.")'
elif [[ -z "$py_path" ]] || ! "$py_path" -c 'import sys; sys.exit(sys.version_info[:2] not in ((3, 11), (3, 12)))'; then
  py_path=3.12
fi


# ===========================================================
#                 Virtual Environment Creation
# ===========================================================
if [[ ! -x .venv/bin/python ]]; then
  if [[ -n "$uv_path" ]]; then
    "$uv_path" venv --python "$py_path" .venv
  else
    "$py_path" -m venv .venv || {
      printf '%s\n' 'Install python3-venv or uv, then repeat bash generate.sh --init.' >&2
      exit 1
    }
  fi
fi


# ===========================================================
#                 CPU Dependency Installation
# ===========================================================
if [[ -n "$uv_path" ]]; then
  "$uv_path" pip install --torch-backend cpu --python .venv/bin/python -r requirements.txt
else
  .venv/bin/python -m pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
fi
