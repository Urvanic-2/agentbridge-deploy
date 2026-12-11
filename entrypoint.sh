#!/bin/sh
# The MCP stdio transport whitelists subprocess env to HOME/PATH, so the
# provider key cannot reach the MCP server via environment. Write it to a
# 0600 file the provider MCP server reads by path. No-op when unset.
if [ -n "$ANTHROPIC_API_KEY" ]; then
  umask 077
  printf %s "$ANTHROPIC_API_KEY" > /tmp/anthropic_key
fi
if [ -n "$OPENAI_API_KEY" ]; then
  umask 077
  printf %s "$OPENAI_API_KEY" > /tmp/openai_key
fi
uvicorn src.api.control_plane:app --host 0.0.0.0 --port 8000 &
UVPID=$!
python3 /app/scripts/bootstrap_identity.py || true
wait $UVPID
