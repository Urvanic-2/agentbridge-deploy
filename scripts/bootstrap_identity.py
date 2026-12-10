"""Idempotent bootstrap: register subtrax-control-plane identity once, persist to /data."""
import os, json, time, urllib.request, urllib.error

KEY = os.environ.get("AGENTBRIDGE_ADMIN_KEY", "")
DEST = "/data/subtrax-identity.json"

def call(method, path, body=None):
    req = urllib.request.Request(
        "http://127.0.0.1:8000" + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-Admin-Key": KEY, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}
    except Exception:
        return 0, {}

def main():
    if not KEY:
        print("bootstrap: no admin key; skipping", flush=True); return
    for _ in range(30):
        st, _ = call("GET", "/health")
        if st == 200: break
        time.sleep(2)
    if os.path.exists(DEST):
        print("bootstrap: identity file exists; skipping registration", flush=True)
    else:
        st, resp = call("POST", "/control/identities", {"agent_id": "subtrax-control-plane"})
        print("bootstrap: identity POST status", st, flush=True)
        if st in (200, 201) and resp.get("private_key_hex"):
            fd = os.open(DEST, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.write(fd, json.dumps(resp).encode()); os.close(fd)
            print("bootstrap: identity persisted for", resp.get("agent_id"), flush=True)
        else:
            print("bootstrap: identity not persisted; keys:", sorted(resp.keys()), flush=True)
    st, _ = call("PUT", "/control/budgets/subtrax-control-plane", {"spend_limit": 120})
    print("bootstrap: budget PUT status", st, flush=True)
    st, _ = call("GET", "/control/audit/export")
    print("bootstrap: audit export status", st, flush=True)

if __name__ == "__main__":
    main()
