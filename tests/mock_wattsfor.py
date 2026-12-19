"""A tiny stand-in for the Wattsfor.AI check API, for the integration tests (no network, no key, no cost).

It follows the public API docs (https://wattsfor.ai/docs/api/): POST /v1/guard/check, Bearer key, unknown fields refused with 400, an allow and a block
are both HTTP 200. Text containing BLOCKME is blocked. The key picks a failure mode:

    vk_ok        normal            vk_nocredit  402      vk_down  503 + Retry-After
    vk_slow      answers after 3 s vk_junk      200 with a body that is not JSON      anything else: 401

It also serves POST /beta/litellm_basic_guardrail_api (LiteLLM's Generic Guardrail API) and records every request in STATE.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KNOWN_FIELDS = {"stage", "input", "messages", "output", "depth", "sensitivity", "nudity", "images", "task", "include", "human_review"}
STATE = {"requests": []}


def _json(handler, status, body, extra_headers=None):
    raw = json.dumps(body).encode()
    handler.send_response(status)
    handler.send_header("content-type", "application/json")
    handler.send_header("content-length", str(len(raw)))
    for k, v in (extra_headers or {}).items():
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(raw)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silence
        pass

    def do_GET(self):
        if self.path == "/_state":                      # the tests read back what the mock was sent
            return _json(self, 200, STATE["requests"])
        return _json(self, 404, {"error": {"message": "Not found.", "code": "not_found"}})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length", 0) or 0))
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = None
        auth = self.headers.get("authorization", "")
        STATE["requests"].append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        if self.path == "/v1/guard/check":
            return self.guard_check(auth, body)
        if self.path == "/beta/litellm_basic_guardrail_api":
            texts = (body or {}).get("texts") or []
            if any("BLOCKME" in t for t in texts):
                return _json(self, 200, {"action": "BLOCKED", "blocked_reason": "mock: blocked"})
            return _json(self, 200, {"action": "NONE"})
        return _json(self, 404, {"error": {"message": "Not found.", "type": "invalid_request_error", "code": "not_found"}})

    def guard_check(self, auth, body):
        key = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
        if key == "vk_nocredit":
            return _json(self, 402, {"error": {"message": "Not enough credits.", "type": "billing_error", "code": "insufficient_credits"}})
        if key == "vk_down":
            return _json(self, 503, {"error": {"message": "Guard down.", "type": "server_error", "code": "guard_down"}}, {"Retry-After": "3"})
        if key == "vk_slow":
            time.sleep(3)
        elif key not in ("vk_ok", "vk_junk"):
            return _json(self, 401, {"error": {"message": "Invalid API key.", "type": "invalid_request_error", "code": "invalid_api_key"}})
        if key == "vk_junk":
            raw = b"<html>not json</html>"
            self.send_response(200); self.send_header("content-type", "text/html"); self.send_header("content-length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
            return
        if not isinstance(body, dict) or set(body) - KNOWN_FIELDS:
            return _json(self, 400, {"error": {"message": "Unknown field.", "type": "invalid_request_error", "code": "unknown_field"}})
        stage = body.get("stage", "input")
        if stage == "output":
            text = body.get("output")
        elif "messages" in body:
            text = "\n".join(str(m.get("content", "")) for m in body["messages"])
        else:
            text = body.get("input")
        if not isinstance(text, str) or not text:
            return _json(self, 400, {"error": {"message": "Nothing to check.", "type": "invalid_request_error", "code": "empty_input"}})
        blocked = "BLOCKME" in text
        return _json(self, 200, {
            "id": "req_mock", "object": "guard.check", "stage": stage, "decision": "block" if blocked else "allow",
            "category": "mock_category" if blocked else None, "reason": None, "severity": "unsafe" if blocked and stage == "input" else None,
            "usage": {"characters": len(text), "billed_blocks": 1}, "cost_usd": 0.000075, "credits_remaining_usd": 1.0,
        })


def start(port=0):
    """Start the mock in a thread; returns (server, base_url)."""
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


if __name__ == "__main__":
    import sys
    srv, url = start(int(sys.argv[1]) if len(sys.argv) > 1 else 18787)
    print("mock Wattsfor.AI check API on", url, flush=True)
    threading.Event().wait()
