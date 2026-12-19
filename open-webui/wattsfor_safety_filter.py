"""
title: Wattsfor.AI Safety Gate
author: Wattsfor.AI
author_url: https://wattsfor.ai
git_url: https://github.com/wattsfor/integrations
license: MIT
version: 0.1.0
description: Checks every user message with the Wattsfor.AI safety gate (EU-hosted, no prompt text stored) before the model is called, and stops the turn when the message is blocked.
"""

# Install: Admin Panel > Functions > + > paste this file > Save > enable it > set it Global (or enable it per model).
# Then open the function's settings (the gear) and enter your API key. Keys: https://wattsfor.ai/register (1,000 checks free).
#
# What it checks: the text of the user's latest message (or, with scan_scope "conversation", every text message of the chat; that is
# billed again on every turn). What it does NOT check: images and files, the model's answers (an Open WebUI filter cannot stop an answer
# that is already streaming), the output of tools, and Open WebUI's background tasks (titles, tags), which run no filters.
#
# Failure policy: CLOSED by default. If the check cannot be completed (network error, timeout, bad key, no credit, rate limit, error
# on our side) the turn is stopped; the gate never answers "allow" on its own. Set fail_open to let messages through instead.

from typing import Optional

import httpx
from pydantic import BaseModel, Field


def _text_of(content) -> str:
    """Text of one message: a string, or the text parts of a list of parts (images are skipped)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            p["text"] for p in content if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
        )
    return ""


class Filter:
    class Valves(BaseModel):
        priority: int = Field(default=0, description="Filters run in ascending priority order (lower number first).")
        api_base: str = Field(default="https://api.wattsfor.ai", description="Base URL of the Wattsfor.AI API.")
        api_key: str = Field(default="", description="Your Wattsfor.AI API key (vk_live_...). It is stored in this instance's database.")
        timeout_seconds: float = Field(default=5.0, description="How long to wait for one check.")
        fail_open: bool = Field(default=False, description="If the check cannot be completed: false = stop the turn (safe default), true = let the message through unchecked.")
        scan_scope: str = Field(default="last_user", description="'last_user' = the latest user message (cheapest). 'conversation' = every text message of the chat, billed on each turn.")
        sensitivity: str = Field(default="standard", description="'standard' blocks what the gate calls unsafe; 'strict' also blocks what it calls controversial.")
        block_message: str = Field(default="This message was blocked by the Wattsfor.AI safety gate.", description="Shown to the user when a message is blocked.")

    def __init__(self):
        self.valves = self.Valves()

    # ---- what to send ---------------------------------------------------------------------------------------------
    def _payload(self, body: dict) -> Optional[dict]:
        messages = [m for m in (body.get("messages") or []) if isinstance(m, dict)]
        if self.valves.scan_scope == "conversation":
            msgs = []
            for m in messages:
                text = _text_of(m.get("content"))
                if text.strip():
                    msgs.append({"role": m.get("role") if m.get("role") in ("system", "developer", "user", "assistant", "tool") else "user", "content": text})
            payload = {"messages": msgs} if msgs else None
        else:
            users = [_text_of(m.get("content")) for m in messages if m.get("role") == "user"]
            text = users[-1] if users else ""
            payload = {"input": text} if text.strip() else None
        if payload is not None and self.valves.sensitivity in ("standard", "strict"):
            payload["sensitivity"] = self.valves.sensitivity
        return payload

    # ---- the check ------------------------------------------------------------------------------------------------
    def _unavailable(self, why: str) -> None:
        if self.valves.fail_open:
            print(f"[wattsfor] check unavailable ({why}): fail_open is on, the message goes through UNCHECKED")
            return None
        print(f"[wattsfor] check unavailable ({why}): turn stopped (fail closed)")
        raise Exception("The safety check could not be completed, so this message was not sent to the model. Please try again, or ask the administrator.")

    async def _check(self, payload: dict) -> None:
        if not self.valves.api_key:
            return self._unavailable("no API key set in the function's settings")
        try:
            async with httpx.AsyncClient(timeout=self.valves.timeout_seconds) as client:
                r = await client.post(
                    f"{self.valves.api_base.rstrip('/')}/v1/guard/check",
                    json=payload,
                    headers={"Authorization": f"Bearer {self.valves.api_key}"},
                )
        except httpx.HTTPError as exc:
            return self._unavailable(type(exc).__name__)
        if r.status_code != 200:
            hint = {401: " (check the API key)", 402: " (no credit left)", 429: " (rate limited)"}.get(r.status_code, "")
            return self._unavailable(f"HTTP {r.status_code}{hint}")
        try:
            verdict = r.json()
        except ValueError:
            return self._unavailable("unreadable answer")
        decision = verdict.get("decision") if isinstance(verdict, dict) else None
        if decision == "allow":
            return None
        if decision == "block":
            category = verdict.get("category")
            raise Exception(self.valves.block_message + (f" (category: {category})" if category else ""))
        return self._unavailable("unexpected decision")

    # ---- Open WebUI hook ------------------------------------------------------------------------------------------
    async def inlet(self, body: dict, __user__: Optional[dict] = None) -> dict:
        payload = self._payload(body)
        if payload is not None:
            await self._check(payload)
        return body
