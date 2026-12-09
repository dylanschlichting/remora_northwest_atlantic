#!/bin/bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CONDA=/global/u2/d/dylan617/miconda3/bin/activate

test -f "$CONDA" || { echo "Missing conda activation script: $CONDA" >&2; exit 1; }
source "$CONDA" xroms_new

python "$SCRIPT_DIR/repair_bry_2012.py" "$@"
