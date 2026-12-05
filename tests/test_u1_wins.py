"""U1 wins (2026-12): the print setup says what changed on a toolhead, names what a busy U1 is doing, and can stop a
print whose mapped toolhead is empty (opt-in)."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "u1control"), os.path.join(ROOT, "tests")]

import fakes  # noqa: E402

fakes.install_orca()

import i18n  # noqa: E402
import u1  # noqa: E402

PLA = {"loaded": True, "type": "PLA", "colour": "#FF0000", "vendor": "Elegoo", "official": False}


class WhatChanged(unittest.TestCase):
    """Win 2: the head's change in words: material, colour, vendor or the spool, never just "T2 changed"."""

    def test_each_fact_is_named_with_before_and_after(self):
        say = u1.head_change
        self.assertEqual(say(PLA, {**PLA, "type": "PETG"}), "PLA → PETG")
        self.assertEqual(say(PLA, {**PLA, "colour": "#00FF00"}), "#FF0000 → #00FF00")
        self.assertEqual(say(PLA, {**PLA, "vendor": "Sunlu"}), "Elegoo → Sunlu")
        self.assertEqual(say(PLA, {**PLA, "loaded": False, "type": ""}), "PLA → empty")
        self.assertEqual(say({**PLA, "loaded": False, "type": ""}, PLA), "empty → PLA")
        self.assertEqual(say(PLA, {**PLA, "official": True}), "the spool")
        self.assertEqual(say(PLA, PLA), "")

    def test_the_words_follow_the_language(self):
        i18n.use("de")
        self.addCleanup(i18n.use, "en")
        self.assertNotIn("empty", u1.head_change(PLA, {**PLA, "loaded": False, "type": ""}))


if __name__ == "__main__":
    unittest.main()
