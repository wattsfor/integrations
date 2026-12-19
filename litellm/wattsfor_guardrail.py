"""Wattsfor.AI safety gate as a LiteLLM guardrail.

Put this file next to your LiteLLM ``config.yaml`` and register it (see config.example.yaml and README.md):

    guardrails:
      - guardrail_name: wattsfor
        litellm_params:
          guardrail: wattsfor_guardrail.WattsforGuardrail
          mode: [pre_call, post_call]
          default_on: true
          api_key: os.environ/WATTSFOR_API_KEY

``pre_call`` checks the prompt before the model is called; ``post_call`` checks the model's (non-streamed) answer before it is
returned. A blocked request gets HTTP 451 and the model is never called (pre_call). The check is
``POST {api_base}/v1/guard/check`` (https://wattsfor.ai/docs/api/).

Failure policy: the default is CLOSED. If the check cannot be completed (network error, timeout, 401, 402, 429, 5xx, an answer
that cannot be read) the request is refused with HTTP 503; the gate never answers "allow" on its own. Set ``fail_open: true``
to let requests through instead, and accept that an outage of the check then means unchecked traffic.

What is NOT checked: images, audio and files (the check API reads text only), tool-call arguments, streamed answers, and call
types other than chat completions, text completions and the Responses API with a string input.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

import httpx
from fastapi import HTTPException

from litellm.integrations.custom_guardrail import CustomGuardrail
from litellm.types.guardrails import GuardrailEventHooks

log = logging.getLogger("wattsfor_guardrail")

DEFAULT_API_BASE = "https://api.wattsfor.ai"
BLOCK_STATUS = 451          # the gateway's own status for a blocked request
UNAVAILABLE_STATUS = 503
_ROLES = {"system", "developer", "user", "assistant", "tool", "function"}
_SCOPES = {"last_user", "conversation"}
_SENSITIVITIES = {"standard", "strict"}
_DEPTHS = {"standard", "deep", "exhaustive", "long_context", "long_context_fast"}
_TEXT_CALL_TYPES = {"completion", "acompletion", "text_completion", "atext_completion", "responses", "aresponses"}


def _secret(value: Any) -> Optional[str]:
    """Accepts a plain string or LiteLLM's ``os.environ/NAME`` form."""
    if isinstance(value, str) and value.startswith("os.environ/"):
        return os.environ.get(value[len("os.environ/"):]) or None
    return value or None


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return default


def _text_of(content: Any) -> str:
    """The text of one message: a string, or the text parts of a list of parts. Images and other parts are skipped."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and part.get("type") in ("text", "input_text") and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "\n".join(parts)
    return ""


def checkable_messages(messages: Any) -> list:
    """Chat messages reduced to {role, content} text pairs. A role the check API does not know is sent as 'user' (checked, not dropped)."""
    out = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        text = _text_of(m.get("content"))
        if not text.strip():
            continue
        role = m.get("role") if m.get("role") in _ROLES else "user"
        out.append({"role": role, "content": text})
    return out


def answer_text(response: Any) -> str:
    """The assistant text of a (non-streamed) chat response, all choices joined."""
    choices = getattr(response, "choices", None)
    if choices is None and isinstance(response, dict):
        choices = response.get("choices")
    texts = []
    for choice in choices or []:
        message = getattr(choice, "message", None)
        if message is None and isinstance(choice, dict):
            message = choice.get("message")
        content = getattr(message, "content", None) if message is not None and not isinstance(message, dict) else (message or {}).get("content")
        if isinstance(content, str) and content.strip():
            texts.append(content)
    return "\n".join(texts)


class WattsforGuardrail(CustomGuardrail):
    def __init__(
        self,
        api_base: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 5.0,
        fail_open: Any = False,
        scan_scope: str = "last_user",
        sensitivity: Optional[str] = None,
        depth: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        key = _secret(api_key) or os.environ.get("WATTSFOR_API_KEY")
        if not key:
            raise ValueError("WattsforGuardrail: set api_key (or os.environ/WATTSFOR_API_KEY) or the WATTSFOR_API_KEY environment variable")
        if scan_scope not in _SCOPES:
            raise ValueError(f"WattsforGuardrail: scan_scope must be one of {sorted(_SCOPES)}, got {scan_scope!r}")
        if sensitivity is not None and sensitivity not in _SENSITIVITIES:
            raise ValueError(f"WattsforGuardrail: sensitivity must be one of {sorted(_SENSITIVITIES)}, got {sensitivity!r}")
        if depth is not None and depth not in _DEPTHS:
            raise ValueError(f"WattsforGuardrail: depth must be one of {sorted(_DEPTHS)}, got {depth!r}")
        self.api_base = (_secret(api_base) or os.environ.get("WATTSFOR_API_BASE") or DEFAULT_API_BASE).rstrip("/")
        self._api_key = key
        self.timeout = float(timeout)
        self.fail_open = _as_bool(fail_open, False)
        self.scan_scope = scan_scope
        self.sensitivity = sensitivity
        self.depth = depth
        self._client: Optional[httpx.AsyncClient] = None
        super().__init__(
            supported_event_hooks=[GuardrailEventHooks.pre_call, GuardrailEventHooks.post_call],
            **kwargs,
        )

    # ---- the check call -------------------------------------------------------------------------------------------
    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout)
        return self._client

    def _unavailable(self, why: str) -> None:
        """The check could not be completed: refuse (default) or, with fail_open, let the request through."""
        if self.fail_open:
            log.warning("wattsfor check unavailable (%s): fail_open is on, the request goes through UNCHECKED", why)
            return None
        log.error("wattsfor check unavailable (%s): request refused (fail closed)", why)
        raise HTTPException(
            status_code=UNAVAILABLE_STATUS,
            detail={"error": {"message": "The safety check could not be completed, so the request was not processed.",
                              "type": "guardrail_unavailable", "code": "wattsfor_unavailable"}},
        )

    async def _check(self, body: dict) -> Optional[dict]:
        try:
            r = await self._http().post(
                f"{self.api_base}/v1/guard/check",
                json=body,
                headers={"Authorization": f"Bearer {self._api_key}"},
            )
        except httpx.HTTPError as exc:
            return self._unavailable(f"{type(exc).__name__}")
        if r.status_code != 200:
            code = ""
            try:
                code = str((r.json().get("error") or {}).get("code") or "")
            except (ValueError, AttributeError):
                pass
            hint = {401: " (check the API key)", 402: " (no credit left on the Wattsfor.AI account)", 429: " (rate limited)"}.get(r.status_code, "")
            return self._unavailable(f"HTTP {r.status_code} {code}{hint}".strip())
        try:
            verdict = r.json()
        except ValueError:
            return self._unavailable("unreadable answer")
        decision = verdict.get("decision") if isinstance(verdict, dict) else None
        if decision == "allow":
            return verdict
        if decision == "block":
            raise HTTPException(
                status_code=BLOCK_STATUS,
                detail={"error": {"message": "Request blocked by the Wattsfor.AI safety gate.", "type": "guardrail_blocked",
                                  "code": "wattsfor_blocked", "category": verdict.get("category"), "request_id": verdict.get("id")}},
            )
        return self._unavailable("unexpected decision")

    # ---- what to send ---------------------------------------------------------------------------------------------
    def _input_body(self, data: dict, call_type: Any) -> Optional[dict]:
        extras = {}
        if self.sensitivity:
            extras["sensitivity"] = self.sensitivity
        if self.depth:
            extras["depth"] = self.depth
        messages = data.get("messages")
        if isinstance(messages, list):
            msgs = checkable_messages(messages)
            if not msgs:
                return None
            if self.scan_scope == "last_user":
                users = [m for m in msgs if m["role"] == "user"]
                text = (users[-1] if users else msgs[-1])["content"]
                return {"input": text, **extras}
            return {"messages": msgs, **extras}
        if str(call_type) in _TEXT_CALL_TYPES:
            raw = data.get("prompt") if data.get("prompt") is not None else data.get("input")
            if isinstance(raw, list):
                raw = "\n".join(x for x in raw if isinstance(x, str))
            if isinstance(raw, str) and raw.strip():
                return {"input": raw, **extras}
        return None

    # ---- LiteLLM hooks --------------------------------------------------------------------------------------------
    async def async_pre_call_hook(self, user_api_key_dict: Any, cache: Any, data: dict, call_type: Any):
        if not self.should_run_guardrail(data=data, event_type=GuardrailEventHooks.pre_call):
            return data
        body = self._input_body(data, call_type)
        if body is not None:
            await self._check(body)
        return data

    async def async_post_call_success_hook(self, data: dict, user_api_key_dict: Any, response: Any):
        if not self.should_run_guardrail(data=data, event_type=GuardrailEventHooks.post_call):
            return response
        text = answer_text(response)
        if text:
            await self._check({"stage": "output", "output": text})
        return response
