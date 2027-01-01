"""The panel beside KiCad's editor window (dock.py), with a stand-in for Windows."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "plugin"))
os.environ.setdefault("POWERLAB_ASSISTANT_STANDALONE", "1")

from powerlab_assistant import dock  # noqa: E402

WORK = (0, 0, 1920, 1040)
PANEL, PCB, SCH = 1, 10, 20


class Win:
    """Windows that move at once (stuck: that don't move at all)."""

    EVENT_LOCATION, EVENT_FOREGROUND = 0x800B, 3

    def __init__(self):
        self.rects = {PANEL: (1500, 100, 1880, 900)}
        self.max, self.normal, self.min = set(), {}, set()
        self.order, self.front, self.drag, self.stuck = [PCB, SCH], (None, None), None, False
        self.log = []

    def add(self, hwnd, rect, maximized=False):
        self.rects[hwnd] = self.normal[hwnd] = rect
        if maximized:
            self.maximize(hwnd)

    def maximize(self, hwnd):
        self.normal[hwnd], self.rects[hwnd] = self.rects[hwnd], WORK
        self.max.add(hwnd)

    def editors(self, pid, titles): return {h: h in self.min for h in self.order if h in self.rects}
    def pid_of(self, hwnd): return 7
    def exists(self, hwnd): return hwnd in self.rects
    def foreground(self): return self.front
    def zoomed(self, hwnd): return hwnd in self.max
    def moving(self, hwnd): return hwnd == self.drag
    def scale(self, hwnd): return 1
    def work_area(self, hwnd): return WORK
    def frame(self, hwnd): return self.rects[hwnd]
    def placement(self, hwnd): return self.normal[hwnd]
    def watch(self, pid, callback): return "hooks"
    def unwatch(self, watched): self.log.append("unwatch")
    def raise_window(self, hwnd): self.log.append(("raise", hwnd))
    def put_below(self, hwnd, above, own=False): self.log.append(("below", hwnd, above))

    def set_frame(self, hwnd, rect, own=False):
        if own or not self.stuck:
            self.rects[hwnd] = rect

    def set_placement(self, hwnd, normal, maximized):
        self.max.discard(hwnd)
        self.rects[hwnd] = normal
        if maximized:
            self.maximize(hwnd)

    def unmaximize(self, hwnd, rect):
        if not self.stuck:
            self.max.discard(hwnd)
            self.rects[hwnd] = rect


class Geometry(unittest.TestCase):
    def test_room_beside_the_editor_leaves_it_alone(self):
        self.assertEqual(dock.fit((100, 50, 1500, 900), WORK, 380), (100, 50, 1500, 900))

    def test_no_room_makes_it_narrower(self):
        self.assertEqual(dock.fit((100, 50, 1900, 900), WORK, 380), (100, 50, 1540, 900))

    def test_a_narrow_one_at_the_edge_moves_left(self):
        self.assertEqual(dock.fit((1200, 50, 1900, 900), WORK, 380), (900, 50, 1540, 900))

    def test_a_title_bar_above_the_screen_comes_back(self):
        self.assertEqual(dock.fit((7, -120, 1913, 1030), WORK, 380), (7, 0, 1540, 1030))

    def test_panel_stays_on_the_screen_except_while_dragging(self):
        editor = (1000, 50, 1800, 900)
        self.assertEqual(dock.beside(editor, WORK, 380), (1540, 50, 1920, 900))
        self.assertEqual(dock.beside(editor, WORK, 380, moving=True), (1800, 50, 2180, 900))

    def test_rightmost_of_editors_side_by_side(self):
        left, right = (0, 0, 800, 1000), (800, 0, 1540, 1000)
        self.assertEqual(dock.anchor(SCH, {SCH: left, PCB: right}), PCB)
        self.assertEqual(dock.anchor(PCB, {SCH: left, PCB: right}), PCB)
        self.assertEqual(dock.anchor(SCH, {SCH: WORK, PCB: WORK}), SCH)  # one over the other

    def test_what_a_drag_meant(self):
        start = (1540, 0, 1920, 1000)
        for end, did in (((1400, 0, 1920, 1000), "left"), ((1540, 0, 1800, 1000), "right"),
                         ((1550, 8, 1930, 1008), "back"), ((1300, 90, 1680, 1090), "detach"),
                         ((1540, 90, 1920, 1090), "detach"), ((1540, 0, 1920, 700), "back")):
            self.assertEqual(dock.drag_result(start, end), did, end)


class Docking(unittest.TestCase):
    def setUp(self):
        self.win, self.shown, self.now = Win(), [], 0.0
        self.dock = dock.Dock(PANEL, 7, ["PCB Editor"], self.win, lambda fn: None, self.shown.append,
                              clock=lambda: self.now)

    def look(self):
        self.now += 1
        self.dock.refresh()

    def test_maximized_then_closed(self):
        self.win.add(PCB, (100, 100, 1100, 800), maximized=True)
        self.dock.start()
        self.assertEqual(self.win.rects[PCB], (0, 0, 1540, 1040))
        self.assertEqual(self.win.rects[PANEL], (1540, 0, 1920, 1040))
        self.look()
        self.dock.stop()
        self.assertIn(PCB, self.win.max)
        self.assertEqual(self.win.normal[PCB], (100, 100, 1100, 800))
        self.assertIn("unwatch", self.win.log)

    def test_maximize_again_goes_back_to_the_normal_size(self):
        self.win.add(PCB, (100, 100, 1100, 800), maximized=True)
        self.dock.start()
        self.look()
        self.win.maximize(PCB)
        self.look()
        self.assertEqual(self.win.rects[PCB], (100, 100, 1100, 800))
        self.look()
        self.assertEqual(self.win.rects[PANEL], (1100, 100, 1480, 800))
        self.win.maximize(PCB)
        self.look()
        self.assertEqual(self.win.rects[PCB], (0, 0, 1540, 1040))

    def test_a_size_the_user_chose_since_is_kept(self):
        self.win.add(PCB, (100, 100, 1900, 800))
        self.dock.start()
        self.look()
        self.assertEqual(self.win.rects[PCB], (100, 100, 1540, 800))
        self.win.rects[PCB] = (200, 200, 1000, 900)
        self.look()
        self.dock.stop()
        self.assertEqual(self.win.rects[PCB], (200, 200, 1000, 900))

    def test_an_editor_that_cannot_be_moved_is_asked_once(self):
        self.win.add(PCB, (100, 100, 1900, 800))
        self.win.stuck = True
        asked = []
        move = self.win.set_frame
        self.win.set_frame = lambda h, r, own=False: (own or asked.append(r), move(h, r, own))
        self.dock.start()
        for _ in range(5):
            self.look()
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.win.rects[PANEL], (1540, 100, 1920, 800))

    def test_follows_while_the_user_drags(self):
        self.win.add(PCB, (100, 100, 1100, 800))
        self.dock.start()
        self.win.drag = PCB
        self.win.rects[PCB] = (900, 200, 1900, 900)
        self.dock.on_event(self.win.EVENT_LOCATION, PCB)
        self.assertEqual(self.win.rects[PANEL], (1900, 200, 2280, 900))
        self.win.drag = None
        self.look()
        self.assertEqual(self.win.rects[PANEL][2], 1920)

    def test_hides_with_the_editors_and_goes_to_the_active_one(self):
        self.win.add(PCB, (0, 0, 1200, 900))
        self.win.add(SCH, (50, 50, 1000, 700))
        self.win.front = (SCH, SCH)
        self.dock.start()
        self.assertEqual(self.dock.target, SCH)
        self.win.min = {SCH}
        self.win.front = (99, 99)  # another program
        self.look()
        self.assertEqual(self.dock.target, PCB)
        self.win.min = {SCH, PCB}
        self.look()
        self.assertEqual(self.shown, [False])
        self.win.min = {SCH}
        self.look()
        self.assertEqual(self.shown, [False, True])

    def test_in_front_with_kicad_but_under_its_dialogs(self):
        self.win.add(PCB, (0, 0, 1200, 900))
        self.dock.start()
        for front, did in (((PCB, PCB), ("raise", PANEL)), ((55, PCB), ("below", PANEL, 55))):
            self.win.front = front
            self.dock.on_event(self.win.EVENT_FOREGROUND, front[0])
            self.assertEqual(self.win.log[-1], did)
        self.dock.on_activate()
        self.assertEqual(self.win.log[-1], ("below", PCB, PANEL))

    def test_the_panels_left_edge_moves_the_border(self):
        self.win.add(PCB, (100, 100, 1100, 800), maximized=True)
        self.dock.start()
        self.look()
        self.dock.drag_start()
        self.win.rects[PANEL] = (1420, 0, 1920, 1040)
        self.dock.drag_size()
        self.assertEqual(self.win.rects[PCB][2], 1420)
        self.assertEqual(self.dock.drag_end(), "width")
        self.assertEqual(self.dock.width, 500)
        self.look()
        self.dock.stop()
        self.assertIn(PCB, self.win.max)

    def test_dragged_away(self):
        self.win.add(PCB, (100, 100, 1100, 800))
        self.dock.start()
        self.dock.drag_start()
        self.win.rects[PANEL] = (1300, 300, 1680, 1000)
        self.assertEqual(self.dock.drag_end(), "detach")

    def test_only_the_project_manager(self):
        self.dock.start()
        self.assertEqual(self.win.rects[PANEL], (1500, 100, 1880, 900))
        self.assertEqual(self.shown, [])


if __name__ == "__main__":
    unittest.main()
