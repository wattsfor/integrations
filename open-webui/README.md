# Wattsfor.AI safety gate for Open WebUI

A Filter function that checks each user message with the Wattsfor.AI safety gate before the model is called, and stops the turn when the message is blocked. EU-hosted, no prompt text stored. It replaces the archived "LLM Guard" filter pipeline: the `open-webui/pipelines` repository was archived on 29 Oct 2026 and its README says to use Functions instead.

## Install

1. Get an API key at https://wattsfor.ai/register (the first 1,000 checks are free).
2. In Open WebUI: **Admin Panel > Functions > +**, paste [wattsfor_safety_filter.py](wattsfor_safety_filter.py), save.
3. Enable it and make it **Global** (or enable it on chosen models).
4. Open the function's settings (the gear) and enter the API key. The key is stored in the Open WebUI database.

## Settings (valves)

`api_key`; `api_base` (default `https://api.wattsfor.ai`); `timeout_seconds` (5); `fail_open` (false); `scan_scope` (`last_user` or `conversation`); `sensitivity` (`standard` or `strict`); `block_message`; `priority`.

## Behaviour

- Harmless message: passes. Blocked message: the turn stops and the model is not called (the filter raises with `block_message` and the category).
- **Fail closed by default:** if the check cannot be completed (no key, network, timeout, 401, 402, 429, 5xx) the turn is stopped. `fail_open` lets the message through unchecked.
- Each check is billed per started 1,000 characters. `conversation` scope re-sends the chat on every turn.

## What it does not check

Images and files; the model's answers (a filter cannot stop an answer that is already streaming); tool output; Open WebUI's background tasks (titles, tags), which run no filters.

## Tested

11 unit tests of the hook against a mock of our API, and, on 19 Dec, **a real Open WebUI 0.14.3 with the live Wattsfor.AI API** (throwaway instance, fake model, real Chrome; `../tests/openwebui_setup_and_probe.py` and `../tests/openwebui_ui_probe.py`):

- The function installs, is recognised as a `filter`, can be made Global and takes the API key in its settings.
- A harmless message reaches the model and the reply appears ([screenshot](screenshots/harmless-message-passes.png)).
- **A blocked message is shown in the chat, inside the assistant's reply, as a grey info box: "This message was blocked by the Wattsfor.AI safety gate. (category: cyberoffense)"** ([screenshot](screenshots/harmful-message-blocked.png)). The user's own message stays in the chat and the model is never called. Through the API the same block is HTTP 400 with `{"detail": "<the message>"}`. Open WebUI also writes an `ERROR` line with the same text in its server log; that is how it reports a filter that raises, not a fault.
- The user can keep chatting afterwards: the next harmless message gets a normal reply ([screenshot](screenshots/chat-continues-after-block.png)).

Found by this test and fixed: the file header used to declare `requirements: httpx`, which makes Open WebUI run `pip install httpx` when the function is saved. That failed wherever pip or the network is not available ("Error creating function"), and `httpx` already ships with Open WebUI, so the line was removed. A filter that fails to install means **no filtering at all**, so keep this file free of `requirements:`.

Not covered: an Open WebUI version other than 0.14.3, a real upstream model, and per-model (non-global) activation.
