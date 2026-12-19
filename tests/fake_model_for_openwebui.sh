#!/usr/bin/env bash
# A fake OpenAI-compatible model on http://127.0.0.1:14011/v1, so Open WebUI has something to talk to while you try the filter.
# It answers every message with a fixed sentence: no model, no network, no cost. Stop it with Ctrl-C.
#   PY=/path/to/python-with-litellm tests/fake_model_for_openwebui.sh
set -eu
PY="${PY:-python3}"; LITELLM="${LITELLM:-$(dirname "$PY")/litellm}"
WORK="$(mktemp -d)"; MASTER="sk-fake-$(openssl rand -hex 12)"
if curl -s -m 1 "http://127.0.0.1:14011/health/liveliness" >/dev/null 2>&1; then echo "port 14011 is already in use" >&2; exit 1; fi
cat > "$WORK/config.yaml" <<EOF
model_list:
  - model_name: fake-model
    litellm_params: {model: openai/gpt-4o, api_key: sk-fake, mock_response: "Hello! This is a fixed reply from the fake model: the safety filter let your message through."}
EOF
echo "In Open WebUI: Admin Panel > Settings > Connections > OpenAI API > +"
echo "   URL: http://127.0.0.1:14011/v1     Key: $MASTER     (then pick the model 'fake-model' in a chat)"
cd "$WORK" && LITELLM_MASTER_KEY="$MASTER" exec "$LITELLM" --config config.yaml --port 14011
