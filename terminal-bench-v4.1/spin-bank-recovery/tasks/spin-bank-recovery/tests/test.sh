#!/usr/bin/env bash
set -euo pipefail
chmod 700 /tests /logs/verifier
chmod 755 /app
exec python3 -E -s -B /tests/grade.py
