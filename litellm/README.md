# Wattsfor.AI guardrail for LiteLLM

Checks prompts (and, optionally, answers) with the Wattsfor.AI safety gate before they reach, or leave, your models. EU-hosted, no prompt text stored.

## Install

1. Get an API key at https://wattsfor.ai/register (the first 1,000 checks are free). `export WATTSFOR_API_KEY=vk_live_...`
2. Copy [wattsfor_guardrail.py](wattsfor_guardrail.py) next to your LiteLLM `config.yaml`.
3. Add the guardrail to the config (full example: [config.example.yaml](config.example.yaml)):

```yaml
guardrails:
  - guardrail_name: wattsfor
    litellm_params:
      guardrail: wattsfor_guardrail.WattsforGuardrail
      mode: [pre_call, post_call]
      default_on: true
      api_key: os.environ/WATTSFOR_API_KEY
```
4. Restart the proxy. Needs `httpx` (installed with LiteLLM).

## Behaviour

| situation | result |
|---|---|
| harmless prompt | passes, nothing changed |
| blocked prompt (`pre_call`) | HTTP 451, **the model is never called**; the error carries `wattsfor_blocked`, the category and a request id |
| blocked answer (`post_call`, non-streamed) | HTTP 451 |
| the check cannot be done (network, timeout, 401, 402, 429, 5xx, unreadable answer) | **HTTP 503, request refused (fail closed, the default)**; `fail_open: true` lets it through unchecked and logs a warning |

Options (all optional, under `litellm_params`): `api_base` (default `https://api.wattsfor.ai`), `timeout` (5 s), `fail_open` (false), `scan_scope` (`last_user`, or `conversation`), `sensitivity` (`standard` or `strict`), `depth` (`standard`, `deep`, `exhaustive`, `long_context`, `long_context_fast`).

**Cost.** Each check is billed per started 1,000 characters of the text sent. `post_call` doubles the number of checks. `scan_scope: conversation` re-sends the whole text history on every turn, so its cost grows with the length of the chat; the default `last_user` checks only the newest user message, which misses an attack spread over several turns.

## What it does not check

Images, audio and files; tool-call arguments; **streamed answers** (shown in the tests: they pass through); call types other than chat completions, text completions and Responses API string input (embeddings are skipped). `during_call` mode is refused at start-up.

## Tested

LiteLLM 1.114.2, Python 3.12: 24 unit tests, plus a real proxy with a mock model (`../tests/e2e_litellm.sh`). Also once against the live API on 19 Dec (`../tests/live_check.sh`): a harmless prompt passed, a harmful one got HTTP 451 with category `cyberoffense`.
