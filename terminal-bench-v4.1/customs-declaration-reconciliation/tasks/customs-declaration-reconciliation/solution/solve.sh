#!/usr/bin/env bash
set -euo pipefail
install -m 644 /solution/close.py /app/output/
python3 -B /solution/outturn.py /app/desk > /app/output/landings.json
python3 -B /solution/transit.py /app/desk > /app/output/transit.json
