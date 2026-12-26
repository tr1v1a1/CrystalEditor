#!/usr/bin/env bash
set +x
set -euo pipefail


# ===========================================================
#        External LLM API Configuration (Live Run Only)
# ===========================================================
# Only run accepts --allow-paid. The Python runner checks the track and budget.
readonly live_command=run


# ===========================================================
#              Evaluation & Runtime Configuration
# ===========================================================
mode=${1:-help}
readonly mode


# ===========================================================
#             Path Resolution & Credential Loading
# ===========================================================
# Delegate environment selection and credential isolation to the shared runner.
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
readonly runner="$PWD/generate.sh"


# ===========================================================
#                   CLI Mode Dispatch & Help
# ===========================================================
usage() {
  printf '%s\n' 'Usage: bash editor.sh [command] [options]' ''
  printf '  %-16s %s\n' \
    'test'         'Run the offline test suite.' \
    'smoke-test'   'Probe the MP and static instruments.' \
    'run --help'   'Show search options and payment controls.' \
    'verify'       'Check public results and the report.' \
    'check-env'    'Check the installed environment and resources.' \
    'help'         'Show this help.'
}

case "$mode" in
  "$live_command"|test|smoke-test|verify|check-env) shift ;;
  help|--help|-h) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac


# ===========================================================
#                  Execution & Runner Handoff
# ===========================================================
exec bash "$runner" "--$mode" "$@"
