import asyncio
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness.chat import chat
from harness.memory import recall
from harness.tools import open_store
from tests.mock import scripted, text, tool_use


class ChatTest(unittest.TestCase):
    def test_chats_until_ctrl_d_then_remembers(self):
        create, _ = scripted([tool_use(("get_order", {"order_id": 1001})), text("It shipped.")])
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(out), \
                mock.patch("builtins.input", side_effect=["where is 1001?", EOFError]):
            asyncio.run(chat(create, Path(tmp)))
            store = open_store(str(Path(tmp) / "memory.db"))
            self.assertEqual(recall(store, "C-101")[0]["outcome"], "It shipped.")
            store.close()
        self.assertIn("agent> It shipped.", out.getvalue())
        self.assertIn("(2 model calls)", out.getvalue())

    def test_ctrl_c_still_closes_the_trace_and_remembers(self):
        create, _ = scripted([tool_use(("get_order", {"order_id": 1001})), text("It shipped.")])
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), \
                mock.patch("harness.chat._read_line", side_effect=["where is 1001?", asyncio.CancelledError]):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(chat(create, Path(tmp)))
            store = open_store(str(Path(tmp) / "memory.db"))
            self.assertEqual(len(recall(store, "C-101")), 1)
            store.close()

    def test_says_why_the_harness_stopped(self):
        create, _ = scripted([])  # every call fails
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(out), \
                mock.patch("builtins.input", side_effect=["hi"]):
            asyncio.run(chat(create, Path(tmp)))
        self.assertIn("[harness stopped the session: error (RuntimeError", out.getvalue())


if __name__ == "__main__":
    unittest.main()
