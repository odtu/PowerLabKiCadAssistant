"""Keep the panel attached to the right side of KiCad's editor window (Windows only for now).

The panel stays a program and a window of its own, so a problem in it can't take KiCad down;
it only behaves like a part of the editor:
- it sits at the editor's right edge, as high as the editor, and follows it when it's moved or
  resized; the editor is made narrower when there is no room beside it;
- it goes to the editor the user works in, hides while the editors are minimized, and comes to
  the front and goes behind other programs with them;
- dragging the panel's left edge moves the border between the two; dragging the panel away by
  its title detaches it;
- a maximized editor becomes one that fills the screen but for the panel. Maximize again goes
  back to the size from before, as in a normal window.
Closing or detaching the panel gives the editor its old size back.

The geometry is in plain functions; the Windows calls are in dock_win (tests pass a stand-in).
"""

import time

WIDTH, MIN_WIDTH = 380, 300  # at 100 % scaling
MIN_EDITOR, MIN_HEIGHT = 640, 460
DETACH = 24  # px the panel has to be dragged to come off
WAIT = 0.6  # s for KiCad's window to get where it was asked to


def near(a, b, tolerance=2):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def fit(editor, work, width, least=MIN_EDITOR):
    """The editor's rectangle with room for the panel at its right: narrower if needed, and
    only moved left when it would get narrower than `least`. A title bar above the screen (a
    size KiCad saved) comes back onto it."""
    left, top, right, bottom = editor
    top = max(top, work[1])
    if right + width <= work[2]:
        return left, top, right, bottom
    right = work[2] - width
    if right - left < least:
        left = max(work[0], min(left, right - least))
    return left, top, right, bottom


def beside(editor, work, width, moving=False, height=MIN_HEIGHT):
    """The panel's rectangle at the editor's right edge, kept on the screen unless the user is
    dragging the editor just now."""
    _, top, right, bottom = editor
    if not moving:
        right = max(work[0], min(right, work[2] - width))
        top = max(top, work[1])
        bottom = min(max(bottom, top + height), work[3])
    return right, top, right + width, bottom


def anchor(active, rects):
    """Which editor the panel goes to: the active one, or with editors side by side the
    rightmost, so the panel doesn't cover the one beside it."""
    best = active
    for hwnd, r in rects.items():
        a = rects[active]
        side_by_side = r[0] >= a[2] - 16 and min(a[3], r[3]) - max(a[1], r[1]) > 0
        if side_by_side and r[2] > rects[best][2]:
            best = hwnd
    return best


def drag_result(start, end):
    """What the user did to the panel's window: 'left' / 'right' (dragged that edge), 'detach'
    or 'back' (too little to mean anything)."""
    moved = [abs(e - s) for s, e in zip(start, end)]
    left, right = moved[0] > 2, moved[2] > 2
    if left != right:
        return "left" if left else "right"
    whole = left or (moved[1] > 2 and moved[3] > 2)  # moved as a whole, not one edge dragged
    return "detach" if whole and max(moved) > DETACH else "back"


class Before:
    """How an editor was before the dock changed it."""

    def __init__(self, placement, maximized, rect, now):
        self.placement, self.maximized, self.rect, self.now = placement, maximized, rect, now
        self.filled = maximized  # it fills the screen beside the panel, in place of maximized


class Dock:
    """Keeps one panel window beside one KiCad's editors. `later(fn)` runs fn soon on the GUI
    thread; `show(bool)` shows or hides the panel without taking the focus."""

    def __init__(self, hwnd, pid, titles, win, later, show, width=WIDTH, clock=time.monotonic):
        self.hwnd, self.pid, self.titles, self.win = hwnd, pid, tuple(titles), win
        self.later, self.show, self.clock = later, show, clock
        self.width = max(MIN_WIDTH, width)  # at 100 % scaling
        self.on = False
        self.parked = False  # hidden because the editors are minimized
        self.active = self.target = None  # the editor worked in, the one the panel is at
        self.before = {}  # hwnd -> Before
        self.asked = None  # (hwnd, rect, until): KiCad's window is on its way there
        self.refused = None  # (hwnd, rect it stayed at, rect asked for)
        self.drag = None  # the panel's rectangle when the user started dragging it
        self.watched = self.queued = None

    # ---- on and off ----

    def start(self):
        self.on = True
        self.parked = False
        self.refused = None
        self.refresh()

    def stop(self):
        """Let go of the editors and give them their size back."""
        if not self.on:
            return
        self.on = False
        active = self.active  # last, so it ends up in front
        if self.watched:
            self.win.unwatch(self.watched)
        self.watched = self.asked = self.drag = self.active = self.target = None
        self.parked = False
        for hwnd, was in sorted(self.before.items(), key=lambda item: item[0] == active):
            if not self.win.exists(hwnd) or self.win.zoomed(hwnd) or not near(self.win.frame(hwnd), was.now):
                continue  # closed, minimized, or the user has given it another size since
            if was.maximized:
                self.win.set_placement(hwnd, was.placement, True)
            else:
                self.win.set_frame(hwnd, was.rect)
        self.before = {}

    # ---- what happens in KiCad ----

    def on_event(self, event, hwnd):
        if not self.on:
            return
        if event == self.win.EVENT_LOCATION:
            if hwnd != self.target or self.drag:
                return
            if self.win.moving(hwnd):
                self.follow(hwnd)
                return
        elif event == self.win.EVENT_FOREGROUND:
            self.come_along()
        if not self.queued:  # a burst of events is one look
            self.queued = True
            self.later(self.refresh)

    def come_along(self):
        """KiCad came to the front: so does the panel, but under KiCad's dialogs."""
        front, main = self.win.foreground()
        if self.parked or main not in self.win.editors(self.pid, self.titles):
            return
        if front == main:
            self.win.raise_window(self.hwnd)
        else:
            self.win.put_below(self.hwnd, front, own=True)

    def on_activate(self):
        """The user clicked the panel: the editor comes up with it."""
        if self.on and not self.parked:
            for hwnd in {self.target, self.active}:
                if hwnd and self.win.exists(hwnd):
                    self.win.put_below(hwnd, self.hwnd)

    def follow(self, hwnd):
        rect = self.win.frame(hwnd)
        if hwnd in self.before and not near(rect, self.before[hwnd].now):
            self.before[hwnd].filled = False
        self.place(beside(rect, self.win.work_area(hwnd), self.pixels(hwnd), moving=True))

    def refresh(self):
        """Find the editor to be at and get there. Also called every second, for anything
        that came without an event."""
        self.queued = None
        if not self.on or self.drag:
            return
        editors = self.win.editors(self.pid, self.titles)
        if not editors:  # only the project manager: the panel stays where it is
            self.active = self.target = None
            self.park(False)
            return
        if not self.watched:
            self.pid = self.pid or self.win.pid_of(next(iter(editors)))
            self.watched = self.win.watch(self.pid, self.on_event)
        shown = [h for h, minimized in editors.items() if not minimized]
        if not shown:
            self.park(True)
            return
        main = self.win.foreground()[1]
        if main in shown:
            self.active = main
        elif self.active not in shown:
            self.active = shown[0]
        work = self.win.work_area(self.active)
        rects = {h: self.win.frame(h) for h in shown
                 if h == self.active or self.win.work_area(h) == work}
        self.target = anchor(self.active, rects)
        self.settle(self.target, work)
        self.park(False)

    def park(self, hide):
        if hide != self.parked:
            self.parked = hide
            self.show(not hide)
            if not hide:
                self.later(self.refresh)  # the borders are only known once it's shown

    # ---- moving the windows ----

    def pixels(self, hwnd):
        return round(self.width * self.win.scale(hwnd))

    def place(self, rect):
        if not near(self.win.frame(self.hwnd), rect, 0):
            self.win.set_frame(self.hwnd, rect, own=True)

    def settle(self, hwnd, work):
        width, scale = self.pixels(hwnd), self.win.scale(hwnd)
        height = round(MIN_HEIGHT * scale)
        if self.win.moving(hwnd):
            self.follow(hwnd)
            return
        zoomed, rect = self.win.zoomed(hwnd), self.win.frame(hwnd)
        if self.asked and self.asked[0] == hwnd:
            _, want, until = self.asked
            if zoomed or not near(rect, want):
                if self.clock() < until:
                    self.place(beside(want, work, width, height=height))
                    return
                self.refused = (hwnd, rect, want)  # a minimum size, or a KiCad run as administrator
            self.asked = None
        was = self.before.get(hwnd)
        if zoomed:
            if was and was.filled and not (self.refused and self.refused[0] == hwnd):
                del self.before[hwnd]  # maximize pressed a second time: back to the normal size
                self.win.set_placement(hwnd, was.placement, False)
                return
            want = work[0], work[1], work[2] - width, work[3]
        else:
            if was and was.filled and not near(rect, was.now):
                was.filled = False
            want = fit(rect, work, width, round(MIN_EDITOR * scale))
        if (zoomed or not near(want, rect)) and self.refused != (hwnd, rect, want):
            self.ask(hwnd, rect, want, zoomed)
            rect = want
        self.place(beside(rect, work, width, height=height))

    def ask(self, hwnd, rect, want, zoomed=False):
        was = self.before.get(hwnd)
        if was and not zoomed and near(rect, was.now):
            was.now = want
        else:
            self.before[hwnd] = Before(self.win.placement(hwnd), zoomed, rect, want)
        self.asked = (hwnd, want, self.clock() + WAIT)
        if zoomed:
            self.win.unmaximize(hwnd, want)
        else:
            self.win.set_frame(hwnd, want)

    # ---- the user drags the panel's own window ----

    def drag_start(self):
        if self.on and self.target:
            self.drag = self.win.frame(self.hwnd)
            was = self.before.get(self.target)
            if was and not near(self.win.frame(self.target), was.now):
                del self.before[self.target]  # the user has given it a size of their own since

    def drag_size(self):
        """While the panel's left edge is dragged, the editor's right edge goes with it."""
        if self.drag and self.win.exists(self.target):
            rect = self.win.frame(self.hwnd)
            if drag_result(self.drag, rect) == "left":
                self.widen(rect[0])

    def drag_end(self):
        """Returns 'detach', 'width' (the panel has a new width) or None."""
        if not self.drag:
            return None
        start, rect, self.drag = self.drag, self.win.frame(self.hwnd), None
        did = drag_result(start, rect)
        if did == "detach":
            return did
        if did in ("left", "right") and self.win.exists(self.target):
            scale, work = self.win.scale(self.target), self.win.work_area(self.target)
            most = max(MIN_WIDTH, (work[2] - work[0]) / scale - MIN_EDITOR)
            self.width = round(min(max((rect[2] - rect[0]) / scale, MIN_WIDTH), most))
            if did == "left":
                self.widen(start[2] - self.pixels(self.target))
        self.later(self.refresh)
        return "width" if did in ("left", "right") else None

    def widen(self, right):
        """Put the editor's right edge there."""
        hwnd = self.target
        rect = self.win.frame(hwnd)
        least = round(MIN_EDITOR * self.win.scale(hwnd))
        want = rect[0], rect[1], max(right, rect[0] + least), rect[3]
        if not near(want, rect, 0):
            if hwnd in self.before:
                self.before[hwnd].now = rect  # on its way: still a size the dock gave it
            self.ask(hwnd, rect, want)
