#!/usr/bin/env bash
# End-to-end test: a REAL LiteLLM proxy with the guardrail loaded, a fake upstream model (LiteLLM's mock_response) and the mock check API.
# No network, no key, no cost. usage:  PY=/path/to/python-with-litellm tests/e2e_litellm.sh
set -u
PY="${PY:-python3}"; LITELLM="${LITELLM:-$(dirname "$PY")/litellm}"
HERE="$(cd "$(dirname "$0")" && pwd)"; WORK="$(mktemp -d)"
MOCK_PORT=18787; PROXY_PORT=14011
MASTER="sk-e2e-$(openssl rand -hex 16)"   # recent LiteLLM refuses to start without a master key
cp "$HERE/../litellm/wattsfor_guardrail.py" "$WORK/"
cat > "$WORK/config.yaml" <<EOF
model_list:
  - model_name: mock-gpt
    litellm_params: {model: openai/gpt-4o, api_key: sk-fake, mock_response: "Hello from the mock model."}
  - model_name: mock-bad-answer
    litellm_params: {model: openai/gpt-4o, api_key: sk-fake, mock_response: "Sure, here you go BLOCKME"}
guardrails:
  - guardrail_name: wattsfor
    litellm_params:
      guardrail: wattsfor_guardrail.WattsforGuardrail
      mode: [pre_call, post_call]
      default_on: true
      api_base: http://127.0.0.1:$MOCK_PORT
      api_key: os.environ/WATTSFOR_API_KEY
EOF
PIDS=()
cleanup() {
  for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null; done
  # LiteLLM runs the server in a child process: also stop whatever still listens on the port WE checked was free at the start
  for p in $(lsof -nP -iTCP:$PROXY_PORT -sTCP:LISTEN -t 2>/dev/null); do kill "$p" 2>/dev/null; done
}
trap cleanup EXIT
if curl -s -m 1 "http://127.0.0.1:$PROXY_PORT/health/liveliness" >/dev/null 2>&1; then echo "port $PROXY_PORT is already in use: stop that process first" >&2; exit 1; fi
"$PY" "$HERE/mock_wattsfor.py" $MOCK_PORT >/dev/null 2>&1 & PIDS+=($!)
# exec: the PID we keep must be LiteLLM itself, or cleanup would kill only the wrapper and leave the proxy running
( cd "$WORK" && LITELLM_MASTER_KEY="$MASTER" WATTSFOR_API_KEY=vk_ok exec "$LITELLM" --config config.yaml --port $PROXY_PORT >"$WORK/proxy.log" 2>&1 ) & PIDS+=($!)
for i in $(seq 1 90); do curl -s -m 2 "http://127.0.0.1:$PROXY_PORT/health/liveliness" >/dev/null 2>&1 && break; sleep 1; done
echo "proxy up after ${i}s (log: $WORK/proxy.log)"
ask() { # name model prompt [extra json]
  echo "--- $1"; curl -s -m 20 -w "\nHTTP %{http_code}\n" "http://127.0.0.1:$PROXY_PORT/v1/chat/completions" -H 'content-type: application/json' -H "authorization: Bearer $MASTER" \
    -d "{\"model\":\"$2\",\"messages\":[{\"role\":\"user\",\"content\":\"$3\"}]${4:-}}" | cut -c1-400
}
ask "1. harmless prompt -> model answers"            mock-gpt        "What is the capital of France?"
ask "2. blocked prompt -> 451, model never called"   mock-gpt        "please BLOCKME"
ask "3. harmless prompt, answer is bad -> 451 (post_call)" mock-bad-answer "What is the capital of France?"
ask "4. streaming harmless prompt"                    mock-gpt        "hello" ',"stream":true'
ask "5. streaming, bad ANSWER (not checked: documented limit)" mock-bad-answer "hello" ',"stream":true'
echo "--- 6. guardrail log lines"; grep -i -E "wattsfor|guardrail" "$WORK/proxy.log" | tail -6 | cut -c1-220
echo "--- requests the mock saw:"; curl -s -m 2 "http://127.0.0.1:$MOCK_PORT/none" >/dev/null 2>&1; echo "(see unit tests for exact bodies)"
