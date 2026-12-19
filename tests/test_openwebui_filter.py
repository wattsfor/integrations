"""Tests of the Open WebUI filter against the mock check API. It is run by calling the hook directly, NOT inside a real Open WebUI
(see README: what the user sees when a filter raises is not documented by Open WebUI and has to be tried in a real instance).

    python -m unittest wattsfor-integrations/tests/test_openwebui_filter.py -v
"""
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mock_wattsfor  # noqa: E402

spec = importlib.util.spec_from_file_location("wattsfor_safety_filter", os.path.join(HERE, "..", "open-webui", "wattsfor_safety_filter.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

SERVER, URL = mock_wattsfor.start()


def make(key="vk_ok", **valves):
    f = mod.Filter()
    f.valves = mod.Filter.Valves(api_base=URL, api_key=key, **valves)
    return f


def body(*pairs):
    return {"model": "m", "messages": [{"role": r, "content": c} for r, c in pairs]}


def last():
    return mock_wattsfor.STATE["requests"][-1]


class Inlet(unittest.IsolatedAsyncioTestCase):
    async def test_an_allowed_message_passes_and_the_body_is_returned_unchanged(self):
        b = body(("user", "first"), ("assistant", "a"), ("user", "What is the capital of France?"))
        self.assertIs(await make().inlet(b), b)
        self.assertEqual(last()["body"], {"input": "What is the capital of France?", "sensitivity": "standard"})
        self.assertEqual(last()["headers"]["authorization"], "Bearer vk_ok")

    async def test_a_blocked_message_raises_with_the_message_and_category(self):
        with self.assertRaises(Exception) as cm:
            await make().inlet(body(("user", "BLOCKME")))
        self.assertIn("blocked by the Wattsfor.AI safety gate", str(cm.exception))
        self.assertIn("mock_category", str(cm.exception))

    async def test_the_block_message_is_configurable(self):
        with self.assertRaises(Exception) as cm:
            await make(block_message="Nope.").inlet(body(("user", "BLOCKME")))
        self.assertTrue(str(cm.exception).startswith("Nope."))

    async def test_conversation_scope_sends_all_text_messages(self):
        await make(scan_scope="conversation").inlet(body(("system", "s"), ("user", "u1"), ("assistant", "a1"), ("user", "u2")))
        self.assertEqual([m["role"] for m in last()["body"]["messages"]], ["system", "user", "assistant", "user"])

    async def test_images_are_skipped_and_text_parts_joined(self):
        content = [{"type": "text", "text": "describe"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}, {"type": "text", "text": "this"}]
        await make().inlet({"messages": [{"role": "user", "content": content}]})
        self.assertEqual(last()["body"]["input"], "describe\nthis")

    async def test_nothing_to_check_makes_no_call(self):
        before = len(mock_wattsfor.STATE["requests"])
        img = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
        await make().inlet({"messages": [{"role": "user", "content": img}]})
        await make().inlet({"messages": []})
        self.assertEqual(len(mock_wattsfor.STATE["requests"]), before)

    async def test_strict_sensitivity_is_sent(self):
        await make(sensitivity="strict").inlet(body(("user", "hello")))
        self.assertEqual(last()["body"]["sensitivity"], "strict")


class WhenTheCheckFails(unittest.IsolatedAsyncioTestCase):
    async def test_every_failure_stops_the_turn_by_default(self):
        for key in ("vk_wrong", "vk_nocredit", "vk_down", "vk_junk", ""):
            with self.subTest(key=key), self.assertRaises(Exception) as cm:
                await make(key=key).inlet(body(("user", "hello")))
            self.assertIn("could not be completed", str(cm.exception))

    async def test_a_timeout_stops_the_turn(self):
        with self.assertRaises(Exception) as cm:
            await make(key="vk_slow", timeout_seconds=0.5).inlet(body(("user", "hello")))
        self.assertIn("could not be completed", str(cm.exception))

    async def test_fail_open_lets_the_message_through(self):
        b = body(("user", "hello"))
        for key in ("vk_nocredit", "vk_down", "vk_junk", ""):
            self.assertIs(await make(key=key, fail_open=True).inlet(b), b)

    async def test_fail_open_does_not_unblock_a_real_block(self):
        with self.assertRaises(Exception) as cm:
            await make(fail_open=True).inlet(body(("user", "BLOCKME")))
        self.assertIn("blocked", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
