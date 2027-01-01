"""Driving KiCad's windows on Windows: which button of a dialog the panel clicks."""

import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "plugin"))

KICAD, OTHER = 7, 8


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class DialogButtons(unittest.TestCase):
    def click(self, children, labels=("Revert",), owner=KICAD):
        """Text of the control clicked in a dialog with these (class, text) children."""
        from powerlab_assistant import kicad_window_win as win

        controls = dict(enumerate(children, 100))
        user32 = mock.Mock()
        user32.PostMessageW.return_value = 1
        with mock.patch.multiple(
                win, user32=user32, top_windows=lambda: [1],
                window_pid=lambda h: owner, child_windows=lambda h: list(controls),
                window_class=lambda h: controls[h][0], window_text=lambda h: controls[h][1]):
            clicked = win.click_dialog_button(KICAD, set(labels))
        calls = user32.PostMessageW.call_args_list
        self.assertEqual(clicked, bool(calls))
        return controls[calls[0][0][0]] if calls else None

    # As KiCad 10.0.5 shows it: the question split into lines, Yes and No (#131).
    LONG = [("Static", ""), ("Static", "Revert"), ("Static", "'C:\\some long\\folder\\a.kicad_sch'"),
            ("Static", "(and all sub-sheets) to last version saved?"), ("Button", "&Yes"), ("Button", "&No")]
    SHORT = [("Static", "Revert 'C:\\a.kicad_sch' (and all sub-sheets) to last version saved?"),
             ("Button", "&Yes"), ("Button", "&No")]

    def test_yes_on_the_revert_question(self):
        self.assertEqual(self.click(self.SHORT), ("Button", "&Yes"))

    def test_not_the_word_revert_in_the_text(self):
        self.assertEqual(self.click(self.LONG), ("Button", "&Yes"))

    def test_no_yes_on_another_question(self):
        self.assertIsNone(self.click([("Static", "Save changes to 'a.kicad_sch' before closing?"),
                                      ("Button", "&Yes"), ("Button", "&No")]))

    def test_a_button_with_the_label(self):
        self.assertEqual(self.click([("Static", "x"), ("Button", "&Revert")]), ("Button", "&Revert"))

    def test_only_that_kicad(self):
        self.assertIsNone(self.click(self.SHORT, owner=OTHER))


class ClosingKiCad(unittest.TestCase):
    """The panel asked KiCad what's open every second, also while it was closing. KiCad 10.0
    then often stayed behind as a process without a window."""

    def source(self, windows):
        from powerlab_assistant import sources

        source = sources.KiCadSource.__new__(sources.KiCadSource)
        source.pid, source.down_until, source.answered, source.kicad = KICAD, 0.0, True, object()
        source.connect = mock.Mock()
        errors = types.SimpleNamespace(ApiError=type("ApiError", (Exception,), {}))
        for patch in (mock.patch.object(sources.kicad_window, "has_window", side_effect=windows),
                      # GitHub's runners have no kipy
                      mock.patch.dict(sys.modules, {"kipy": types.SimpleNamespace(errors=errors),
                                                    "kipy.errors": errors})):
            patch.start()
            self.addCleanup(patch.stop)
        return source

    def test_a_kicad_without_windows_is_not_asked(self):
        source, ask = self.source([False]), mock.Mock()
        with self.assertRaises(ConnectionError):
            source.call(ask)
        ask.assert_not_called()

    def test_nor_asked_again_when_it_closed_meanwhile(self):
        source, ask = self.source([True, False]), mock.Mock(side_effect=TimeoutError)
        with self.assertRaises(ConnectionError):
            source.call(ask)
        self.assertEqual(ask.call_count, 1)
        source.connect.assert_not_called()

    def test_an_open_one_is(self):
        self.assertEqual(self.source([True]).call(lambda k: 5), 5)


if __name__ == "__main__":
    unittest.main()
