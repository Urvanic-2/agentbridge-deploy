#!/bin/sh
uvicorn src.api.control_plane:app --host 0.0.0.0 --port 8000 &
UVPID=$!
python3 /app/scripts/bootstrap_identity.py || true
wait $UVPID
