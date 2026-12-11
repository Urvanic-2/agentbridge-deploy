"""MCP stdio server exposing one tool, llm.chat, that calls a real provider.

Modes (argv):
  --mode anthropic --key-file /run/secrets/anthropic_key --marker /path/marker.log
      Real Anthropic Messages API call. The marker file gets one line only
      when the provider HTTP request is actually made, so a gateway denial
      can be proven by the marker not growing.
  --mode openai --key-file /run/secrets/openai_key --marker /path/marker.log
      Real OpenAI Chat Completions call, same marker semantics. The
      OPENAI_API_KEY repo secret was added on Urvanic-2/agentbridge-deploy
      on 2026-12-11; the eval workflow must set it as a Fly secret so the
      entrypoint writes /tmp/openai_key. Default model gpt-6-luna (the
      cheapest current OpenAI chat model; gpt-5-mini retired 2026-12-11).
      Stubbed-transport checks live in scripts/provider_adapter_checks.py.
  --mode mechanism --marker /path/marker.log
      Mechanism verification only: records the invocation in the marker and
      returns a fixed, clearly-labelled text. Makes no provider call and
      must never be presented as provider evidence.

The key is read from a file, not the environment: the MCP stdio transport
whitelists subprocess env to HOME/PATH, so Fly secrets cannot reach this
process directly. The deploy entrypoint writes the secret to a 0600 file.

Provider calls sit behind a small transport callable so checks can stub
the HTTP layer: transport(url, headers, payload) -> (status, json_dict).
The default transport uses httpx; tests inject a fake and assert the
request shape and response normalisation without any network or key.
"""
import argparse
import json
import sys
import time

parser = argparse.ArgumentParser()
parser.add_argument("--mode", choices=["anthropic", "openai", "mechanism"], required=True)
parser.add_argument("--key-file", default="")
parser.add_argument("--marker", default="")
parser.add_argument("--model", default="")
args = parser.parse_args()

DEFAULT_MODELS = {
    "anthropic": "claude-haiku-4-5-20251001",
    "openai": "gpt-6-luna",
}


def model_for(mode: str) -> str:
    return args.model or DEFAULT_MODELS.get(mode, "")


def mark(event: str) -> int:
    """Record an invocation; return the total recorded invocations."""
    if not args.marker:
        return -1
    with open(args.marker, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"event": event, "ts": time.time()}) + "\n")
    with open(args.marker, encoding="utf-8") as fh:
        return sum(1 for line in fh if line.strip())


def httpx_transport(url: str, headers: dict, payload: dict):
    import httpx

    resp = httpx.post(url, headers=headers, json=payload, timeout=30.0)
    try:
        data = resp.json()
    except ValueError:
        data = {"raw": resp.text[:300]}
    return resp.status_code, data


def anthropic_call(api_key: str, model: str, prompt: str, max_tokens: int, transport=httpx_transport) -> dict:
    status, data = transport(
        "https://api.anthropic.com/v1/messages",
        {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        },
    )
    if status != 200:
        return {"mode": "anthropic", "error": f"provider HTTP {status}", "detail": json.dumps(data)[:300]}
    text = "".join(
        block.get("text", "") for block in data.get("content", [])
        if block.get("type") == "text"
    )
    return {
        "mode": "anthropic",
        "model": data.get("model"),
        "text": text,
        "usage": data.get("usage"),
        "stop_reason": data.get("stop_reason"),
    }


def openai_call(api_key: str, model: str, prompt: str, max_tokens: int, transport=httpx_transport) -> dict:
    status, data = transport(
        "https://api.openai.com/v1/chat/completions",
        {
            "Authorization": f"Bearer {api_key}",
            "content-type": "application/json",
        },
        {
            "model": model,
            "max_completion_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        },
    )
    if status != 200:
        return {"mode": "openai", "error": f"provider HTTP {status}", "detail": json.dumps(data)[:300]}
    choices = data.get("choices") or []
    text = ""
    if choices:
        text = (choices[0].get("message") or {}).get("content") or ""
    usage = data.get("usage") or {}
    # Normalise to the Anthropic-shaped usage keys the reconciliation
    # module prices (input_tokens/output_tokens), keeping the raw
    # provider usage alongside for audit.
    normalized_usage = {
        "input_tokens": usage.get("prompt_tokens"),
        "output_tokens": usage.get("completion_tokens"),
        "raw": usage,
    }
    return {
        "mode": "openai",
        "model": data.get("model"),
        "text": text,
        "usage": normalized_usage,
        "stop_reason": choices[0].get("finish_reason") if choices else None,
    }


PROVIDER_CALLS = {"anthropic": anthropic_call, "openai": openai_call}


def run_llm_chat(prompt: str = "Say the word ready.", max_tokens: int = 16, transport=httpx_transport) -> str:
    max_tokens = max(1, min(int(max_tokens), 64))
    if args.mode == "mechanism":
        count = mark("mechanism_invocation")
        return json.dumps({
            "mode": "mechanism",
            "text": "mechanism invocation recorded; no provider was called",
            "invocations_recorded": count,
        })
    if not args.key_file:
        return json.dumps({"mode": args.mode, "error": "key file not configured"})
    try:
        with open(args.key_file, encoding="utf-8") as fh:
            api_key = fh.read().strip()
    except OSError as exc:
        return json.dumps({"mode": args.mode, "error": f"key file unreadable: {exc}"})
    if not api_key:
        return json.dumps({"mode": args.mode, "error": "key file empty"})
    count = mark("provider_http_call")
    result = PROVIDER_CALLS[args.mode](api_key, model_for(args.mode), prompt, max_tokens, transport)
    result["invocations_recorded"] = count
    return json.dumps(result)


if __name__ == "__main__":
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("subtrax-provider")

    @mcp.tool(name="llm.chat")
    def llm_chat(prompt: str = "Say the word ready.", max_tokens: int = 16) -> str:
        return run_llm_chat(prompt, max_tokens)

    mcp.run(transport="stdio")
