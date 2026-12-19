# Wattsfor.AI integrations

Plug-ins that put the [Wattsfor.AI](https://wattsfor.ai) safety gate in front of the tools you already use. Each one sends the text to `POST /v1/guard/check` ([API docs](https://wattsfor.ai/docs/api/)), gets an allow or block decision back, and stops a blocked request before the model runs. The service is hosted in the EU and does not store prompt text.

| plug-in | for | how it plugs in |
|---|---|---|
| [litellm/](litellm/) | LiteLLM proxy | a `CustomGuardrail` class: checks the prompt (`pre_call`) and the non-streamed answer (`post_call`) |
| [open-webui/](open-webui/) | Open WebUI | a Filter function: checks each user message (`inlet`) before the model is called |

You need an API key: [wattsfor.ai/register](https://wattsfor.ai/register/) (the first 1,000 checks are free). Each check is billed per started 1,000 characters of the text sent; see the [pricing](https://wattsfor.ai/pricing/).

## Behaviour they share

- **A blocked request never reaches the model.** LiteLLM answers HTTP 451 (the error carries the category and a request id). Open WebUI shows the message "This message was blocked by the Wattsfor.AI safety gate." with the category, inside the chat; the chat continues afterwards ([screenshots](open-webui/screenshots/)).
- **They fail closed.** If the check cannot be completed (network error, timeout, bad key, no credit, rate limit, an error on our side) the request is refused. A safety gate must not answer "allow" on its own. Both have a `fail_open` option if you prefer availability, in which case an outage means unchecked traffic.
- **Text only.** Images, audio and files, tool-call arguments and streamed answers are not checked; each plug-in's README lists what it covers.

## Tested with

LiteLLM 1.114.2 (Python 3.12) and Open WebUI 0.14.3, each against a mock of the API and against the live API; Open WebUI also in a real Chrome. Other versions may work but are not tested.

## Tests

```
PY=/path/to/python-with-litellm                       # litellm[proxy], httpx, pydantic installed
$PY -m unittest tests/test_litellm_guardrail.py tests/test_openwebui_filter.py
PY=$PY tests/e2e_litellm.sh                           # real LiteLLM proxy + mock model + mock check API (about 10 s)
PY=$PY tests/live_check.sh                            # both plug-ins once against the LIVE API with your key (7 checks, fractions of a cent)
```
`tests/mock_wattsfor.py` is a stand-in for the API that follows the [docs](https://wattsfor.ai/docs/api/): text containing `BLOCKME` is blocked, and the key picks a failure (`vk_nocredit` 402, `vk_down` 503, `vk_slow`, `vk_junk`).

To try the Open WebUI filter in a browser, use a throwaway instance on its own port, never one that holds real data: `tests/fake_model_for_openwebui.sh` starts a fake model, `tests/openwebui_setup_and_probe.py <url> <fake-model-key>` installs the filter, and `tests/openwebui_ui_probe.py <url> <screenshot-folder>` drives Chrome through it (needs `playwright` and Google Chrome).

## Notes from testing

- LiteLLM's built-in **Generic Guardrail API** (`guardrail: generic_guardrail_api`) sends the key as `x-api-key: <key>`, not `Authorization: Bearer`, and posts `texts`, `input_type`, `model`, `request_data` and more to `POST /beta/litellm_basic_guardrail_api`. When the endpoint answers `{"action": "BLOCKED", "blocked_reason": ...}` the client gets **HTTP 400** with `blocked_reason` as the message (`tests/e2e_litellm_generic_api.sh` shows it). A no-code integration through that route is not offered yet.
- Streamed answers are not checked by LiteLLM's `post_call` hook: the bad answer in the test streamed straight through.
- Open WebUI runs `pip install` for anything in a function's `requirements:` header when the function is saved, and a failed install means the filter is not installed at all. The filter therefore declares none (`httpx` already ships with Open WebUI).

## Licence

MIT, see [LICENSE](LICENSE).
