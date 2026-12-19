#!/usr/bin/env bash
# Experiment, not a product test: what does LiteLLM's built-in Generic Guardrail API send to a third-party endpoint (headers, body),
# and what does the client get when the endpoint answers BLOCKED? Same setup as e2e_litellm.sh (real proxy, mock model, mock endpoint).
set -u
PY="${PY:-python3}"; LITELLM="${LITELLM:-$(dirname "$PY")/litellm}"
HERE="$(cd "$(dirname "$0")" && pwd)"; WORK="$(mktemp -d)"
MOCK_PORT=18787; PROXY_PORT=14011; MASTER="sk-e2e-$(openssl rand -hex 16)"
cat > "$WORK/config.yaml" <<EOC
model_list:
  - model_name: mock-gpt
    litellm_params: {model: openai/gpt-4o, api_key: sk-fake, mock_response: "Hello from the mock model."}
guardrails:
  - guardrail_name: generic
    litellm_params:
      guardrail: generic_guardrail_api
      mode: pre_call
      default_on: true
      api_base: http://127.0.0.1:$MOCK_PORT
      api_key: os.environ/WATTSFOR_API_KEY
EOC
PIDS=()
cleanup() { for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null; done; for p in $(lsof -nP -iTCP:$PROXY_PORT -sTCP:LISTEN -t 2>/dev/null); do kill "$p" 2>/dev/null; done; }
trap cleanup EXIT
if curl -s -m 1 "http://127.0.0.1:$PROXY_PORT/health/liveliness" >/dev/null 2>&1; then echo "port $PROXY_PORT is already in use" >&2; exit 1; fi
"$PY" "$HERE/mock_wattsfor.py" $MOCK_PORT >/dev/null 2>&1 & PIDS+=($!)
( cd "$WORK" && LITELLM_MASTER_KEY="$MASTER" WATTSFOR_API_KEY=vk_ok exec "$LITELLM" --config config.yaml --port $PROXY_PORT >"$WORK/proxy.log" 2>&1 ) & PIDS+=($!)
for i in $(seq 1 90); do curl -s -m 2 "http://127.0.0.1:$PROXY_PORT/health/liveliness" >/dev/null 2>&1 && break; sleep 1; done
echo "proxy up after ${i}s"
ask() { curl -s -m 20 -w "\nHTTP %{http_code}\n" "http://127.0.0.1:$PROXY_PORT/v1/chat/completions" -H 'content-type: application/json' -H "authorization: Bearer $MASTER" \
  -d "{\"model\":\"mock-gpt\",\"messages\":[{\"role\":\"user\",\"content\":\"$1\"}]}" | cut -c1-500; }
echo "--- harmless"; ask "hello there"
echo "--- blocked by the endpoint (BLOCKED)"; ask "please BLOCKME"
echo "--- what the endpoint was sent (first request)"
curl -s "http://127.0.0.1:$MOCK_PORT/_state" | "$PY" -c "
import json,sys
reqs=[r for r in json.load(sys.stdin) if r['path']=='/beta/litellm_basic_guardrail_api']
r=reqs[0]; print('requests to the endpoint:',len(reqs)); print('headers:',{k:v for k,v in r['headers'].items() if k in ('authorization','content-type','user-agent') or k.startswith('x-')})
print('body keys:',sorted(r['body'])); print('texts:',r['body'].get('texts'),'input_type:',r['body'].get('input_type'))"
