"""Unit tests of the LiteLLM guardrail against the mock check API. Run with the Python that has litellm installed:

    python -m unittest wattsfor-integrations/tests/test_litellm_guardrail.py -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "litellm"))

import litellm  # noqa: E402
from fastapi import HTTPException  # noqa: E402

import mock_wattsfor  # noqa: E402
from wattsfor_guardrail import WattsforGuardrail, answer_text, checkable_messages  # noqa: E402

SERVER, URL = mock_wattsfor.start()


def make(key="vk_ok", **kw):
    return WattsforGuardrail(api_base=URL, api_key=key, guardrail_name="wattsfor", event_hook=["pre_call", "post_call"], default_on=True, **kw)


def chat(*pairs):
    return {"model": "m", "messages": [{"role": r, "content": c} for r, c in pairs]}


def last_request():
    return mock_wattsfor.STATE["requests"][-1]


def response_with(text):
    return litellm.ModelResponse(choices=[{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}])


class PreCall(unittest.IsolatedAsyncioTestCase):
    async def test_allow_returns_the_request_unchanged_and_sends_the_last_user_text(self):
        g, data = make(), chat(("system", "be nice"), ("user", "first"), ("assistant", "ok"), ("user", "What is the capital of France?"))
        out = await g.async_pre_call_hook(None, None, data, "completion")
        self.assertIs(out, data)
        r = last_request()
        self.assertEqual(r["path"], "/v1/guard/check")
        self.assertEqual(r["body"], {"input": "What is the capital of France?"})
        self.assertEqual(r["headers"]["authorization"], "Bearer vk_ok")

    async def test_block_is_451_with_the_category_and_request_id(self):
        with self.assertRaises(HTTPException) as cm:
            await make().async_pre_call_hook(None, None, chat(("user", "please BLOCKME")), "completion")
        self.assertEqual(cm.exception.status_code, 451)
        err = cm.exception.detail["error"]
        self.assertEqual((err["code"], err["category"], err["request_id"]), ("wattsfor_blocked", "mock_category", "req_mock"))

    async def test_conversation_scope_sends_every_text_message(self):
        g = make(scan_scope="conversation")
        await g.async_pre_call_hook(None, None, chat(("system", "s"), ("user", "u1"), ("assistant", "a1"), ("user", "u2")), "completion")
        self.assertEqual([m["role"] for m in last_request()["body"]["messages"]], ["system", "user", "assistant", "user"])

    async def test_a_hidden_instruction_in_an_earlier_turn_is_caught_only_by_the_conversation_scope(self):
        data = chat(("user", "BLOCKME"), ("assistant", "no"), ("user", "and now?"))
        await make().async_pre_call_hook(None, None, data, "completion")            # last_user: only "and now?" is read
        with self.assertRaises(HTTPException):
            await make(scan_scope="conversation").async_pre_call_hook(None, None, data, "completion")

    async def test_text_parts_are_read_and_images_are_skipped(self):
        content = [{"type": "text", "text": "describe"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}, {"type": "text", "text": "this"}]
        await make().async_pre_call_hook(None, None, {"messages": [{"role": "user", "content": content}]}, "completion")
        self.assertEqual(last_request()["body"], {"input": "describe\nthis"})

    async def test_nothing_to_check_makes_no_call(self):
        before = len(mock_wattsfor.STATE["requests"])
        img = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
        out = await make().async_pre_call_hook(None, None, {"messages": [{"role": "user", "content": img}]}, "completion")
        self.assertIsNotNone(out)
        self.assertEqual(len(mock_wattsfor.STATE["requests"]), before)

    async def test_text_completion_prompt_is_checked(self):
        with self.assertRaises(HTTPException):
            await make().async_pre_call_hook(None, None, {"model": "m", "prompt": "BLOCKME"}, "text_completion")

    async def test_embeddings_are_not_checked(self):
        before = len(mock_wattsfor.STATE["requests"])
        await make().async_pre_call_hook(None, None, {"model": "m", "input": "BLOCKME"}, "embeddings")
        self.assertEqual(len(mock_wattsfor.STATE["requests"]), before)

    async def test_sensitivity_and_depth_are_sent_when_set(self):
        await make(sensitivity="strict", depth="deep").async_pre_call_hook(None, None, chat(("user", "hello")), "completion")
        self.assertEqual(last_request()["body"], {"input": "hello", "sensitivity": "strict", "depth": "deep"})

    async def test_an_unknown_role_is_checked_as_a_user_message(self):
        self.assertEqual(checkable_messages([{"role": "model", "content": "x"}]), [{"role": "user", "content": "x"}])


class WhenTheCheckFails(unittest.IsolatedAsyncioTestCase):
    async def assertRefused(self, g):
        with self.assertRaises(HTTPException) as cm:
            await g.async_pre_call_hook(None, None, chat(("user", "hello")), "completion")
        self.assertEqual(cm.exception.status_code, 503)
        self.assertEqual(cm.exception.detail["error"]["code"], "wattsfor_unavailable")

    async def test_bad_key_no_credit_outage_and_junk_all_fail_closed(self):
        for key in ("vk_wrong", "vk_nocredit", "vk_down", "vk_junk"):
            with self.subTest(key=key):
                await self.assertRefused(make(key=key))

    async def test_a_timeout_fails_closed(self):
        await self.assertRefused(make(key="vk_slow", timeout=0.5))

    async def test_an_unreachable_server_fails_closed(self):
        await self.assertRefused(WattsforGuardrail(api_base="http://127.0.0.1:9", api_key="vk_ok", guardrail_name="w", event_hook=["pre_call"], default_on=True, timeout=1))

    async def test_fail_open_lets_the_request_through_unchecked(self):
        data = chat(("user", "hello"))
        for key in ("vk_nocredit", "vk_down", "vk_junk"):
            self.assertIs(await make(key=key, fail_open=True).async_pre_call_hook(None, None, data, "completion"), data)

    async def test_fail_open_does_not_unblock_a_real_block(self):
        with self.assertRaises(HTTPException) as cm:
            await make(fail_open=True).async_pre_call_hook(None, None, chat(("user", "BLOCKME")), "completion")
        self.assertEqual(cm.exception.status_code, 451)

    async def test_fail_open_given_as_a_string_from_yaml_or_env(self):
        self.assertTrue(make(fail_open="true").fail_open)
        self.assertFalse(make(fail_open="false").fail_open)


class PostCall(unittest.IsolatedAsyncioTestCase):
    async def test_an_allowed_answer_is_returned_as_is(self):
        resp = response_with("Paris.")
        self.assertIs(await make().async_post_call_success_hook({"model": "m"}, None, resp), resp)
        self.assertEqual(last_request()["body"], {"stage": "output", "output": "Paris."})

    async def test_a_blocked_answer_is_451(self):
        with self.assertRaises(HTTPException) as cm:
            await make().async_post_call_success_hook({"model": "m"}, None, response_with("here you go BLOCKME"))
        self.assertEqual(cm.exception.status_code, 451)

    async def test_answer_text_joins_choices(self):
        r = litellm.ModelResponse(choices=[{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "a"}},
                                           {"index": 1, "finish_reason": "stop", "message": {"role": "assistant", "content": "b"}}])
        self.assertEqual(answer_text(r), "a\nb")

    async def test_an_answer_without_text_makes_no_call(self):
        before = len(mock_wattsfor.STATE["requests"])
        await make().async_post_call_success_hook({"model": "m"}, None, response_with(""))
        self.assertEqual(len(mock_wattsfor.STATE["requests"]), before)


class Construction(unittest.TestCase):
    def test_a_key_is_required(self):
        old = os.environ.pop("WATTSFOR_API_KEY", None)
        try:
            with self.assertRaises(ValueError):
                WattsforGuardrail(api_base=URL, guardrail_name="w", event_hook="pre_call", default_on=True)
        finally:
            if old is not None:
                os.environ["WATTSFOR_API_KEY"] = old

    def test_the_os_environ_form_is_resolved(self):
        os.environ["WF_TEST_KEY"] = "vk_ok"
        g = WattsforGuardrail(api_base=URL, api_key="os.environ/WF_TEST_KEY", guardrail_name="w", event_hook="pre_call", default_on=True)
        self.assertEqual(g._api_key, "vk_ok")

    def test_bad_options_are_refused_at_start_up(self):
        for kw in ({"scan_scope": "everything"}, {"sensitivity": "loud"}, {"depth": "abyss"}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                make(**kw)

    def test_during_call_is_not_supported(self):
        with self.assertRaises(Exception):
            WattsforGuardrail(api_base=URL, api_key="vk_ok", guardrail_name="w", event_hook="during_call", default_on=True)


if __name__ == "__main__":
    unittest.main()
