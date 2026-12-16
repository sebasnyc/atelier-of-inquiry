import unittest

import atelier_agent_guard as guard
import atelier_brain as b


def run(chunks):
    t = b._Think()
    out = "".join(t.feed(c) for c in chunks) + t.flush()
    return out, t.text


class ThinkLeakTest(unittest.TestCase):
    def test_tagged(self):
        out, th = run(["<thi", "nk>plan it</th", "ink>Hello there."])
        self.assertEqual(out, "Hello there.")
        self.assertIn("plan it", th)

    def test_missing_open_tag(self):
        out, th = run(["Okay, the user wants ", "the time. I should ", "answer briefly.</thi", "nk>\n\nIt's 4 PM."])
        self.assertEqual(out, "It's 4 PM.")
        self.assertIn("the user wants", th)

    def test_plain_answer_streams_early(self):
        t = b._Think()
        first = t.feed("Your Calc III midterm is March 12.")
        self.assertEqual(first, "Your Calc III midterm is March 12.")

    def test_reasoning_like_answer_without_tags(self):
        out, _ = run(["Okay, done. ", "It's on your list."])
        self.assertEqual(out, "Okay, done. It's on your list.")

    def test_think_off_always_sent(self):
        c = {"kind": "ollama"}
        self.assertIs(b._think(c, {"think": False}, ["completion", "tools"]), False)
        self.assertIsNone(b._think(c, {"think": True}, ["completion"]))

    def test_final_clean(self):
        self.assertEqual(guard.clean_text("The user asked hi.</think>Hey!"), "Hey!")
        self.assertEqual(guard.clean_text("<think>x</think>Hey!"), "Hey!")


if __name__ == "__main__":
    unittest.main()
