"""Drive a KiCad editor window on Linux: the same functions as kicad_window_win.

KiCad 10's schematic editor has no save or revert over its API, so the panel clicks the
editor's own File > Save and File > Revert. On Linux that goes through AT-SPI, the desktop's
accessibility interface (PyGObject's Atspi), which doesn't depend on X11 or Wayland and
needs neither the focus nor a permission. Without it the window functions find no editor and
the panel works on the files; access_error then says what is missing.

Process and socket functions use only /proc, and gi is imported when first needed: the
toolbar button's launcher imports this module in a venv that has no gi.

AT-SPI calls belong to the GUI thread (libatspi isn't thread-safe), so the panel keeps its
context poll there, as on Windows. A KiCad that doesn't answer is left alone for a few
seconds instead of stalling every poll.
"""

import os
import select
import shutil
import subprocess
import sys
import time
from collections import namedtuple

# The parts of the macOS module that aren't macOS: KiCad's translations, its dialogs' texts
# and Unix sockets are the same here.
from .kicad_window_mac import (EDITOR_KINDS, KICAD_EXES, ancestor_in, catalog, dialog_choice,
                               internat_dir, language_of, menu_label, has_window, process_running,
                               socket_paths, translate)

# title: in English (see english_title); shown: as on screen; node: its AT-SPI object
Window = namedtuple("Window", "pid title shown node")
Window.__new__.__defaults__ = (None, None)

NO_GI = ("The accessibility bindings for Python are missing. Install PyGObject and the AT-SPI "
         "typelib (Debian/Ubuntu: python3-gi gir1.2-atspi-2.0; Fedora: python3-gobject at-spi2-core; "
         "openSUSE: python3-gobject typelib-1_0-Atspi-2_0), then reopen the panel.")
NO_BUS = "The desktop's accessibility service (AT-SPI) isn't answering."
access_error = ""  # why KiCad's windows can't be driven ("" when they can)


# ---- processes --------------------------------------------------------------------------

def parse_stat(text):
    """(parent pid, exe name) from /proc/<pid>/stat. The name is in brackets and may itself
    hold spaces and brackets."""
    start, end = text.find("("), text.rfind(")")
    fields = text[end + 1:].split()
    if start < 0 or len(fields) < 2 or not fields[1].isdigit():
        return None
    return int(fields[1]), text[start + 1:end]


def processes():
    """{pid: (parent pid, exe name)} of every running process."""
    found = {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as f:
                    entry = parse_stat(f.read())
            except OSError:
                continue  # it ended meanwhile
            if entry:
                found[int(name)] = entry
    return found


def kicad_ancestor(pid):
    """The KiCad process that started pid (pid itself if it is one), or 0."""
    return ancestor_in(processes(), pid)


def kicad_processes():
    """[(pid, has_visible_window)] for every running KiCad."""
    result = []
    for pid, (_, exe) in processes().items():
        if exe.lower() == "kicad":
            nodes = window_nodes(pid)
            result.append((pid, nodes is None or bool(nodes)))  # None: can't tell, not stuck
    return result


# ---- API sockets ------------------------------------------------------------------------

def pipe_names():
    """The API sockets KiCads listen on (instances.find_socket compares lower-case paths)."""
    from . import instances

    return socket_paths(instances.SOCKET_DIR)


def listening_inodes(table, path):
    """Inodes of the sockets listening on path, from /proc/net/unix. A path can be listed more
    than once: a socket whose file was replaced keeps its old name."""
    found = set()
    for line in table.splitlines()[1:]:
        fields = line.split(None, 7)  # Num RefCount Protocol Flags Type St Inode Path
        if len(fields) == 8 and fields[7] == path and fields[3] == "00010000":  # SO_ACCEPTCON
            found.add(fields[6])
    return found


def pipe_server(path):
    """Process id of the KiCad listening on the socket at path, or 0."""
    try:
        with open("/proc/net/unix", encoding="utf-8", errors="replace") as f:
            wanted = {f"socket:[{inode}]" for inode in listening_inodes(f.read(), path)}
    except OSError:
        return 0
    if not wanted:
        return 0
    for pid, (_, exe) in processes().items():
        if exe.lower() not in KICAD_EXES:
            continue
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                try:
                    if os.readlink(f"/proc/{pid}/fd/{fd}") in wanted:
                        return pid
                except OSError:
                    pass
        except OSError:
            pass
    return 0


# ---- AT-SPI -----------------------------------------------------------------------------

CALL_TIMEOUT_MS = 800  # KiCad answers in a few ms unless it is busy
QUIET_FOR = 5.0  # seconds to leave a KiCad alone that didn't answer
DIALOG_ROLES = ("alert", "dialog")
MAX_DEPTH = 8  # of a menu bar or a dialog's buttons below their window
_atspi = None
_quiet = {}  # pid -> until when


def atspi():
    """The Atspi module, or None (access_error says why)."""
    global _atspi, access_error
    if _atspi is None:
        try:
            import gi
            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi
        except (ImportError, ValueError):
            access_error = NO_GI
            return None
        Atspi.init()
        Atspi.set_timeout(CALL_TIMEOUT_MS, CALL_TIMEOUT_MS)
        _atspi = Atspi
    return _atspi


def children(node):
    """A node's children now; raises if its program doesn't answer. libatspi caches them and refreshes the cache from events the
    panel may not have processed yet, so a dialog that just opened would be missed."""
    node.clear_cache_single()
    count = node.get_child_count()
    if count < 0:
        raise TimeoutError("no answer")
    found = (node.get_child_at_index(i) for i in range(count))
    return [child for child in found if child]


def descendants(node, roles, depth=MAX_DEPTH):
    """The nodes below node whose role name is in roles, not looking inside those."""
    for child in children(node):
        if child.get_role_name() in roles:
            yield child
        elif depth > 1:
            yield from descendants(child, roles, depth - 1)


def applications():
    """[(pid, node)] of the programs on the accessibility bus, or None without one."""
    global access_error
    api = atspi()
    if api is None:
        return None
    found = []
    try:
        apps = children(api.get_desktop(0))
    except Exception:  # GLib.Error
        access_error = NO_BUS
        return None
    access_error = ""
    for app in apps:
        try:
            found.append((app.get_process_id(), app))
        except Exception:
            pass  # it ended meanwhile
    return found


def window_nodes(pid):
    """The AT-SPI nodes of a KiCad's windows and dialogs; None if that can't be told."""
    if time.time() < _quiet.get(pid, 0):
        return None
    apps = applications()
    if apps is None:
        return None
    nodes = []
    for owner, app in apps:
        if owner == pid:
            try:
                nodes += children(app)
            except Exception:
                _quiet[pid] = time.time() + QUIET_FOR
                return None
    return nodes


def is_dialog(node):
    """A message box (GTK's own), or a dialog KiCad draws: those are frames, but modal."""
    return node.get_role_name() in DIALOG_ROLES or node.get_state_set().contains(_atspi.StateType.MODAL)


def node_name(node):
    """The node's name now ("" if it is gone)."""
    try:
        node.clear_cache_single()
        return node.get_name() or ""
    except Exception:
        return ""


def menu_bar(node):
    """[(name, node)] of a window's menus."""
    for bar in descendants(node, {"menu bar"}, 3):
        return [(child.get_name() or "", child) for child in children(bar)]
    return []


# ---- KiCad's language -------------------------------------------------------------------

_languages = {}  # KiCad pid -> its catalogue ({} for English)


def preferred_languages(env=None):
    """KiCad's catalogue folders for the session's languages, best first."""
    env = os.environ if env is None else env
    found = []
    for value in (env.get("LC_ALL"), env.get("LC_MESSAGES"), env.get("LANG"),
                  *(env.get("LANGUAGE") or "").split(":")):
        name = (value or "").split(".")[0].split("@")[0]
        for lang in (name, name.split("_")[0]):
            if lang and lang not in ("C", "POSIX") and lang not in found:
                found.append(lang)
    return found


def ui_catalog(pid, nodes=None):
    """The catalogue KiCad pid shows its menus in ({} for English, or while unknown)."""
    if pid in _languages:
        return _languages[pid]
    nodes = window_nodes(pid) if nodes is None else nodes
    titles = [node_name(n) for n in nodes or []]
    bar = []
    try:
        for node in nodes or []:
            bar += [name for name, _ in menu_bar(node)]
    except Exception:
        return {}
    folder = internat_dir()
    everything = sorted(os.listdir(folder)) if folder and os.path.isdir(folder) else []
    lang = language_of(bar, titles, preferred_languages() + everything)
    if lang is None:
        return {}  # nothing to tell by yet
    _languages[pid] = catalog(lang) if lang else {}
    return _languages[pid]


def english_title(title, table):
    """'esp — Şematik Düzenleyici' -> 'esp — Schematic Editor', so the panel's checks on
    titles work in every language."""
    for kind in EDITOR_KINDS if table else ():
        shown = translate(table, kind)
        if shown and title.endswith(" — " + shown):
            return title[:-len(shown)] + kind
    return title


# ---- windows ----------------------------------------------------------------------------

def windows(pid):
    nodes = window_nodes(pid) or []
    if not nodes:
        return []
    table = ui_catalog(pid, nodes)
    return [Window(pid, english_title(name, table), name, node)
            for name, node in ((node_name(n), n) for n in nodes)]


def top_windows():
    """Every window of every running KiCad."""
    return [w for pid, (_, exe) in processes().items() if exe.lower() in KICAD_EXES
            for w in windows(pid)]


def window_text(window):
    return window.title if window else ""


def window_pid(window):
    return window.pid if window else 0


def current_title(window):
    """The window's title now: it changes when the editor's sheet or saved state does."""
    shown = node_name(window.node) if window.node else ""
    return english_title(shown, ui_catalog(window.pid)) if shown else window.title


def find_editor(kind="Schematic Editor", pid=0):
    """The '<project> — Schematic Editor' window of the KiCad with that process id (any
    KiCad if 0), or None."""
    for window in windows(pid) if pid else top_windows():
        if window.title.endswith(kind):
            return window
    return None


def foreground_title(pid=0):
    """Title of the window the user is working in; "" if it isn't one of that KiCad's."""
    api = atspi()
    for window in windows(pid) if pid else top_windows():
        try:
            if api and window.node.get_state_set().contains(api.StateType.ACTIVE):
                return window.title
        except Exception:
            pass
    return ""


def bring_to_front(window):
    """Raise the window. X11 only: Wayland lets no program raise another one's window."""
    shown = node_name(window.node) if window.node else window.shown
    wmctrl = shutil.which("wmctrl")
    if not wmctrl or not os.environ.get("DISPLAY"):
        return
    try:
        out = subprocess.run([wmctrl, "-lp"], capture_output=True, text=True, timeout=3).stdout
        wid = x11_window(out, window.pid, shown)
        if wid:
            subprocess.run([wmctrl, "-ia", wid], capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        pass


def x11_window(listing, pid, title):
    """The id of a process's window with that title, from `wmctrl -lp`, or ""."""
    for line in listing.splitlines():
        fields = line.split(None, 4)  # id desktop pid host title
        if len(fields) == 5 and fields[2] == str(pid) and fields[4] == title:
            return fields[0]
    return ""


def is_dirty(window):
    return current_title(window).startswith("*")


def current_sheet(window):
    """'MCUCore [ESC3Phase/MCU Core] — Schematic Editor' -> 'ESC3Phase/MCU Core'."""
    title = current_title(window).lstrip("*").rsplit(" — ", 1)[0]
    if "[" in title and title.endswith("]"):
        return title[title.index("[") + 1:-1]
    return title


# The schematic selection isn't read with Edit > Copy here: on Wayland a window without the
# focus can't set the clipboard. What the user copies with Ctrl+C in the schematic editor is
# picked up from the clipboard instead, as on macOS.
DRIVES_COPY = False


# KiCad runs a menu command inside its handler for the connection the click came on, and
# reads nothing more from that connection until the command ends. That has two consequences
# while a command shows a dialog (File > Revert's question, an error on File > Save):
# - whoever clicked can't see the dialog on that connection;
# - if anything arrives on that connection, even its end, the next key pressed in KiCad
#   waits for it forever: at-spi2's bridge asks the registry about each key in a main loop
#   of its own, which takes up the waiting message and deadlocks in dbus_connection_dispatch.
# So a menu click goes out from a process of its own, which then keeps its connection open
# and silent until a second process, on another connection, sees KiCad idle again.
CLICK_TIMEOUT = 10
_clickers = []  # menu clickers still waiting for their command to end


def menu_command(window, top, item):
    """Click the editor window's menu `top` > `item` (English labels, shown in KiCad's
    language). Returns True if the item was found and clicked."""
    _clickers[:] = [proc for proc in _clickers if proc.poll() is None]
    try:
        proc = _helper("menu", window.pid, current_title(window), top, item, stdout=subprocess.PIPE)
        ready, _, _ = select.select([proc.stdout], [], [], CLICK_TIMEOUT)
        clicked = bool(ready) and proc.stdout.read(1) == b"1"
        proc.stdout.close()
    except OSError:
        return False
    _clickers.append(proc)
    return clicked


def click_dialog_button(owner_pid, labels):
    """Click a button labelled one of `labels` (English, shown in KiCad's language) in a
    dialog of that process, or Yes on its confirmation question (kicad_window_mac.CONFIRMS).
    The dialog's command goes on after the click's handler is done, so this needs no process."""
    button = find_button(owner_pid, labels)
    try:
        return bool(button and button.do_action(0))
    except Exception:  # GLib.Error: the dialog closed meanwhile
        return False


def _helper(*args, stdout=subprocess.DEVNULL):
    """Start this module's main() in a process of its own. It outlives the panel: its end
    must not reach KiCad while the command runs."""
    code = ("import sys; sys.path.insert(0, sys.argv.pop(1)); "
            "from powerlab_assistant.kicad_window_linux import main; main(sys.argv[1:])")
    folder = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return subprocess.Popen([sys.executable, "-W", "ignore", "-c", code, folder, *map(str, args)],
                            env=dict(os.environ, POWERLAB_ASSISTANT_STANDALONE="1"),
                            stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.DEVNULL,
                            start_new_session=True)


def main(args):
    """The helpers: `menu <pid> <window title> <menu> <item>` clicks, prints 1 (0 if it
    couldn't) and stays until the command ended; `idle <pid>` ends when KiCad is idle."""
    kind, pid, *rest = args
    pid = int(pid)
    if kind == "idle":
        wait_idle(pid)
        return
    waiter = _helper("idle", pid)  # started first: nothing may fail after the click
    try:
        item = find_menu_item(pid, *rest)
        clicked = bool(item and item.do_action(0))
    except Exception:  # GLib.Error: no answer, but KiCad may have got the click
        clicked = False
    try:
        os.write(1, b"1" if clicked else b"0")
        os.close(1)
    except OSError:
        pass  # the panel gave up waiting
    waiter.wait()


def wait_idle(pid, checks=3, step=0.5):
    """Return once KiCad answers and shows no dialog, several times in a row, or is gone."""
    idle = 0
    while idle < checks and process_running(pid):
        time.sleep(step)
        _quiet.clear()
        nodes = window_nodes(pid)
        try:
            busy = nodes is None or any(is_dialog(n) for n in nodes)
        except Exception:
            busy = True
        idle = 0 if busy else idle + 1


def find_menu_item(pid, title, top, item):
    """The node of a menu item of the window with that (English) title, or None."""
    window = next((w for w in windows(pid) if w.title == title), None)
    if not window:
        return None
    table = ui_catalog(pid)
    top, item = (translate(table, t) or t if table else t for t in (top, item))
    for name, menu in menu_bar(window.node):
        if menu_label(name) == top:
            return next((e for e in children(menu) if menu_label(e.get_name()) == item), None)
    return None


def find_button(pid, labels):
    """The node of the dialog button click_dialog_button should click, or None."""
    dialogs = []
    try:
        for node in window_nodes(pid) or []:
            if is_dialog(node):
                parts = list(descendants(node, {"label", "button", "push button"}))
                texts = [p.get_name() or "" for p in parts if p.get_role_name() == "label"]
                dialogs.append(("\n".join(texts), [p for p in parts if p.get_role_name() != "label"]))
        choice = dialog_choice([(text, [b.get_name() or "" for b in buttons]) for text, buttons in dialogs],
                               labels, ui_catalog(pid))
        if not choice:
            return None
        index, label = choice
        return next(b for b in dialogs[index - 1][1] if (b.get_name() or "") == label)
    except Exception:  # the dialog closed meanwhile: the caller asks again
        return None


# ---- clipboard --------------------------------------------------------------------------

_copies = 0
_clipboard = None


def clipboard_sequence():
    """A number that changes whenever anything is copied (GTK's owner-change signal, which
    wx's event loop delivers); 0 without PyGObject."""
    global _clipboard
    if _clipboard is None:
        try:
            import gi
            gi.require_version("Gtk", "3.0")  # the GTK wx runs on
            gi.require_version("Gdk", "3.0")
            from gi.repository import Gdk, Gtk
            _clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD) or False
        except (ImportError, ValueError, TypeError):
            _clipboard = False
        if _clipboard:
            _clipboard.connect("owner-change", _on_copy)
    return _copies


def _on_copy(*_):
    global _copies
    _copies += 1


def save_clipboard():
    """Nothing to save: the clipboard is never overwritten here (DRIVES_COPY)."""
    return None


def restore_clipboard(items, owner=None):
    pass
