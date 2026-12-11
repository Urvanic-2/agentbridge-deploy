"""MCP stdio server exposing one tool, llm.chat, that calls a real provider.

Modes (argv):
  --mode anthropic --key-file /run/secrets/anthropic_key --marker /path/marker.log
      Real Anthropic Messages API call. The marker file gets one line only
      when the provider HTTP request is actually made, so a gateway denial
      can be proven by the marker not growing.
  --mode mechanism --marker /path/marker.log
      Mechanism verification only: records the invocation in the marker and
      returns a fixed, clearly-labelled text. Makes no provider call and
      must never be presented as provider evidence.

The key is read from a file, not the environment: the MCP stdio transport
whitelists subprocess env to HOME/PATH, so Fly secrets cannot reach this
process directly. The deploy entrypoint writes the secret to a 0600 file.
"""
import argparse
import json
import sys
import time

from mcp.server.fastmcp import FastMCP

parser = argparse.ArgumentParser()
parser.add_argument("--mode", choices=["anthropic", "mechanism"], required=True)
parser.add_argument("--key-file", default="")
parser.add_argument("--marker", default="")
parser.add_argument("--model", default="claude-haiku-4-5-20251001")
args = parser.parse_args()

mcp = FastMCP("subtrax-provider")


def mark(event: str) -> int:
    """Record an invocation; return the total recorded invocations."""
    if not args.marker:
        return -1
    with open(args.marker, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"event": event, "ts": time.time()}) + "\n")
    with open(args.marker, encoding="utf-8") as fh:
        return sum(1 for line in fh if line.strip())


@mcp.tool(name="llm.chat")
def llm_chat(prompt: str = "Say the word ready.", max_tokens: int = 16) -> str:
    max_tokens = max(1, min(int(max_tokens), 64))
    if args.mode == "mechanism":
        count = mark("mechanism_invocation")
        return json.dumps({
            "mode": "mechanism",
            "text": "mechanism invocation recorded; no provider was called",
            "invocations_recorded": count,
        })
    if not args.key_file:
        return json.dumps({"mode": "anthropic", "error": "key file not configured"})
    try:
        with open(args.key_file, encoding="utf-8") as fh:
            api_key = fh.read().strip()
    except OSError as exc:
        return json.dumps({"mode": "anthropic", "error": f"key file unreadable: {exc}"})
    if not api_key:
        return json.dumps({"mode": "anthropic", "error": "key file empty"})
    import httpx

    count = mark("provider_http_call")
    resp = httpx.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": args.model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=30.0,
    )
    if resp.status_code != 200:
        return json.dumps({
            "mode": "anthropic",
            "error": f"provider HTTP {resp.status_code}",
            "detail": resp.text[:300],
        })
    data = resp.json()
    text = "".join(
        block.get("text", "") for block in data.get("content", [])
        if block.get("type") == "text"
    )
    return json.dumps({
        "mode": "anthropic",
        "model": data.get("model"),
        "text": text,
        "usage": data.get("usage"),
        "stop_reason": data.get("stop_reason"),
        "invocations_recorded": count,
    })


if __name__ == "__main__":
    mcp.run(transport="stdio")
