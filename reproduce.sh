#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
export CUDA_VISIBLE_DEVICES="" PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_ALLOW_PROTOCOL=file
export GIT_TERMINAL_PROMPT=0 TMPDIR="$PWD" PYTHONNOUSERSITE=1
unset PYTHONPATH PYTHONOPTIMIZE GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_CONFIG_COUNT
umask 022
if [[ $(ulimit -Sv) == unlimited ]] || (( $(ulimit -Sv) > 2097152 )); then
  ulimit -Sv 2097152
fi
python3 -c 'import sys; sys.exit("Python 3.11+ required") if sys.version_info < (3,11) else None'
python3 -B -S -u -m scripts.build
