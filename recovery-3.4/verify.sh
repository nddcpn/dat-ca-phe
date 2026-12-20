#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="recovery:hooks:shared:supervisor:hub:tests"
for file in hooks/*.sh fleet/*.sh recovery/*.sh; do bash -n "$file"; done
python3 -B -m unittest discover -s tests -v
