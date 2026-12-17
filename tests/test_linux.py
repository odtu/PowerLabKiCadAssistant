"""Linux support: paths, /proc and socket lookups, the AT-SPI window driver (on stand-in
nodes), terminals, browsers and install.sh's pins. Runs on every platform; the few tests that
need /proc say so.

    python3 -m unittest discover -s tests -v
"""

import importlib
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:
    import wx  # noqa: F401
except ImportError:  # the stand-ins test_assistant also uses
    wx = types.ModuleType("wx")
    wx.FindWindowByName = lambda *args: None
    wx.Frame = object
    wx.html2 = types.ModuleType("wx.html2")
    sys.modules["wx"] = wx
    sys.modules["wx.html2"] = wx.html2
try:
    import pcbnew  # noqa: F401
except ImportError:
    pcbnew = types.ModuleType("pcbnew")
    pcbnew.ActionPlugin = type("ActionPlugin", (), {"register": lambda self: None})
    sys.modules["pcbnew"] = pcbnew
os.environ["POWERLAB_ASSISTANT_STANDALONE"] = "1"
sys.path.insert(0, os.path.join(ROOT, "plugin"))

from powerlab_assistant import common, config, i18n, kicad_window_linux as linux, review  # noqa: E402

ON_LINUX = sys.platform.startswith("linux")


class States:
    def __init__(self, names):
        self.names = names

    def contains(self, name):
        return name in self.names


class Node:
    """An AT-SPI accessible, as far as the driver uses one."""

    def __init__(self, role, name="", *children, states=(), pid=0):
        self.role, self.name, self.children, self.states, self.pid = role, name, list(children), states, pid
        self.clicked = 0
        self.dead = False

    def clear_cache_single(self):
        pass

    def get_child_count(self):
        return -1 if self.dead else len(self.children)

    def get_child_at_index(self, i):
        return self.children[i]

    def get_role_name(self):
        return self.role

    def get_name(self):
        return self.name

    def get_process_id(self):
        return self.pid

    def get_state_set(self):
        return States(self.states)

    def do_action(self, index):
        self.clicked += 1
        return True


def editor(title="esp — Schematic Editor", **kwargs):
    save, revert = Node("menu item", "Save"), Node("menu item", "Revert...")
    bar = Node("menu bar", "", Node("menu", "File", save, Node("separator"), revert), Node("menu", "Edit"))
    return Node("frame", title, Node("filler", "", bar), **kwargs)


QUESTION = "Revert '/x/esp.kicad_sch' (and all sub-sheets) to last version saved?"


def question(role="alert", text=QUESTION, states=()):
    return Node(role, "Question", Node("filler", "", Node("label", text), Node("panel", "", Node(
        "button", "Yes"), Node("button", "No"))), states=states)


class WindowTests(unittest.TestCase):
    """The driver on stand-in nodes: KiCad 7 has the given windows."""

    def setUp(self):
        self.app = Node("application", "kicad", editor(), pid=7)
        desktop = Node("desktop frame", "main", Node("application", "other", pid=3), self.app)
        api = types.SimpleNamespace(get_desktop=lambda i: desktop,
                                    StateType=types.SimpleNamespace(MODAL="modal", ACTIVE="active"))
        for patch in (mock.patch.object(linux, "_atspi", api),
                      mock.patch.object(linux, "_quiet", {}), mock.patch.object(linux, "_languages", {}),
                      mock.patch.object(linux, "internat_dir", lambda: ""),
                      mock.patch.object(linux, "processes", lambda: {7: (1, "kicad"), 3: (1, "other")})):
            patch.start()
            self.addCleanup(patch.stop)

    def test_finds_the_editor(self):
        self.assertEqual(linux.find_editor(pid=7).title, "esp — Schematic Editor")
        self.assertEqual(linux.find_editor().pid, 7)
        self.assertIsNone(linux.find_editor("PCB Editor", 7))
        self.assertIsNone(linux.find_editor(pid=3))

    def test_title_is_read_again(self):
        window = linux.find_editor(pid=7)
        self.assertFalse(linux.is_dirty(window))
        self.app.children[0].name = "*esp [esp/Power] — Schematic Editor"
        self.assertTrue(linux.is_dirty(window))
        self.assertEqual(linux.current_sheet(window), "esp/Power")

    def test_foreground_window(self):
        self.assertEqual(linux.foreground_title(7), "")
        self.app.children[0].states = ("active",)
        self.assertEqual(linux.foreground_title(7), "esp — Schematic Editor")

    def test_menu_items(self):
        item = linux.find_menu_item(7, "esp — Schematic Editor", "File", "Revert")
        self.assertEqual(item.get_name(), "Revert...")
        self.assertIsNone(linux.find_menu_item(7, "esp — Schematic Editor", "File", "Close"))
        self.assertIsNone(linux.find_menu_item(7, "esp — PCB Editor", "File", "Save"))

    def test_kicad_in_another_language(self):
        turkish = {"&File": "&Dosya", "&Save": "&Kaydet", "Schematic Editor": "Şematik Düzenleyici"}
        bar = Node("menu bar", "", Node("menu", "Dosya", Node("menu item", "Kaydet")))
        self.app.children[0] = Node("frame", "esp — Şematik Düzenleyici", bar)
        with mock.patch.object(linux, "ui_catalog", lambda *a: turkish):
            self.assertEqual(linux.find_editor(pid=7).title, "esp — Schematic Editor")
            item = linux.find_menu_item(7, "esp — Schematic Editor", "File", "Save")
        self.assertEqual(item.get_name(), "Kaydet")

    def test_revert_question_is_answered(self):
        self.assertFalse(linux.click_dialog_button(7, {"Revert"}))
        self.app.children.append(question())
        self.assertTrue(linux.click_dialog_button(7, {"Revert"}))
        yes = next(linux.descendants(self.app.children[1], {"button"}))
        self.assertEqual((yes.name, yes.clicked), ("Yes", 1))

    def test_other_questions_are_left_alone(self):
        self.app.children.append(question(text="Delete everything?"))
        self.assertFalse(linux.click_dialog_button(7, {"Revert"}))

    def test_a_dialog_is_a_message_box_or_a_modal_frame(self):
        self.assertTrue(linux.is_dialog(question()))
        self.assertTrue(linux.is_dialog(question("frame", states=("modal",))))
        self.assertFalse(linux.is_dialog(editor()))

    def test_a_kicad_that_does_not_answer_is_left_alone(self):
        self.app.dead = True
        self.assertIsNone(linux.window_nodes(7))
        self.app.dead = False
        self.assertIsNone(linux.window_nodes(7))  # still in the quiet time
        self.assertEqual(linux.kicad_processes(), [(7, True)])  # not called stuck
        linux._quiet.clear()
        self.assertEqual(len(linux.window_nodes(7)), 1)

    def test_idle_only_without_dialogs(self):
        seen = []

        def sleep(_):  # the question closes after the third look
            seen.append(len(self.app.children))
            if len(seen) == 4:
                self.app.children.pop()

        self.app.children.append(question("frame", states=("modal",)))
        with mock.patch.object(linux.time, "sleep", sleep), \
                mock.patch.object(linux, "process_running", lambda pid: True):
            linux.wait_idle(7, checks=3)
        self.assertEqual(seen, [2, 2, 2, 2, 1, 1])

    def test_idle_when_kicad_is_gone(self):
        with mock.patch.object(linux, "process_running", lambda pid: False):
            linux.wait_idle(7)

    def test_the_clicking_process_stays_until_kicad_is_idle(self):
        """Its end would reach KiCad while the command's dialog is open, and the next key
        pressed there would hang KiCad."""
        order = []
        item = types.SimpleNamespace(do_action=lambda i: order.append("click") or True)
        waiter = types.SimpleNamespace(wait=lambda: order.append("wait"))
        with mock.patch.object(linux, "_helper", lambda *a, **k: order.append(a) or waiter), \
                mock.patch.object(linux, "find_menu_item", lambda *a: item), \
                mock.patch.object(linux.os, "write", lambda fd, data: order.append(data)), \
                mock.patch.object(linux.os, "close", lambda fd: None):
            linux.main(["menu", "7", "esp — Schematic Editor", "File", "Revert"])
        self.assertEqual(order, [("idle", 7), "click", b"1", "wait"])


class ProcTests(unittest.TestCase):
    def test_parse_stat(self):
        self.assertEqual(linux.parse_stat("12 (kicad) S 3 12 12 0"), (3, "kicad"))
        self.assertEqual(linux.parse_stat("12 (a (b) c) S 3 12"), (3, "a (b) c"))
        self.assertIsNone(linux.parse_stat(""))

    def test_listening_inodes(self):
        table = ("Num       RefCount Protocol Flags    Type St Inode Path\n"
                 "0: 00000002 00000000 00010000 0001 01 111 /tmp/kicad/api.sock\n"
                 "0: 00000003 00000000 00000000 0001 03 222 /tmp/kicad/api.sock\n"
                 "0: 00000002 00000000 00010000 0001 01 333 /tmp/kicad/api-9.sock\n"
                 "0: 00000002 00000000 00000000 0002 01 444\n")
        self.assertEqual(linux.listening_inodes(table, "/tmp/kicad/api.sock"), {"111"})

    @unittest.skipUnless(ON_LINUX, "needs /proc")
    def test_server_of_a_socket(self):
        import socket
        with tempfile.TemporaryDirectory() as folder, socket.socket(socket.AF_UNIX) as server:
            path = os.path.join(folder, "api.sock")
            server.bind(path)
            server.listen(1)
            self.assertEqual(linux.pipe_server(path), 0)  # this process is no KiCad
            with mock.patch.object(linux, "KICAD_EXES", {linux.processes()[os.getpid()][1].lower()}):
                self.assertEqual(linux.pipe_server(path), os.getpid())

    def test_window_id_from_wmctrl(self):
        out = ("0x0030  0 11 host esp — Schematic Editor\n"
               "0x0040  0 12 host esp — Schematic Editor\n")
        self.assertEqual(linux.x11_window(out, 12, "esp — Schematic Editor"), "0x0040")
        self.assertEqual(linux.x11_window(out, 12, "esp — PCB Editor"), "")

    def test_languages(self):
        self.assertEqual(linux.preferred_languages({"LANG": "tr_TR.UTF-8", "LANGUAGE": "de:en"}),
                         ["tr_TR", "tr", "de", "en"])
        self.assertEqual(linux.preferred_languages({"LC_ALL": "C"}), [])


class PathTests(unittest.TestCase):
    def reload(self, **env):
        self.addCleanup(importlib.reload, config)
        with mock.patch.object(sys, "platform", "linux"), mock.patch.dict(os.environ, env, clear=True):
            return importlib.reload(config)

    def test_settings_folders(self):
        loaded = self.reload(HOME="/home/u", USERPROFILE="/home/u")
        self.assertTrue(loaded.IS_LINUX)
        self.assertEqual(loaded.KICAD_CONFIG.replace("\\", "/"), "/home/u/.config/kicad/10.0")
        self.assertEqual(loaded.CONFIG_DIR, loaded.LOCAL_DIR)

    def test_kicads_own_override(self):
        loaded = self.reload(HOME="/home/u", USERPROFILE="/home/u", KICAD_CONFIG_HOME="/cfg")
        self.assertEqual(loaded.KICAD_CONFIG.replace("\\", "/"), "/cfg/10.0")

    @unittest.skipUnless(ON_LINUX, "Linux paths")
    def test_the_users_own_programs_come_before_kicads_folder(self):
        with mock.patch.object(config, "kicad_bin", lambda: "/usr/bin"), \
                mock.patch.dict(os.environ, {"PATH": "/home/u/bin:/usr/bin"}):
            path = common.clean_env()["PATH"].split(":")
        self.assertLess(path.index("/home/u/bin"), path.index("/usr/bin"))

    def test_system_language(self):
        with mock.patch.object(sys, "platform", "linux"):
            with mock.patch.dict(os.environ, {"LANG": "tr_TR.UTF-8"}, clear=True):
                self.assertEqual(i18n.system_language(), "tr_TR")
            with mock.patch.dict(os.environ, {"LANG": "C.UTF-8"}, clear=True):
                self.assertEqual(i18n.system_language(), "")


class ProgramTests(unittest.TestCase):
    def which(self, *names):
        return mock.patch("shutil.which", lambda name, **k: "/usr/bin/" + name if name in names else None)

    def test_terminal(self):
        with self.which("gnome-terminal", "konsole", "xterm"):
            self.assertEqual(common.linux_terminal("KDE"), ["/usr/bin/konsole", "-e"])
        with self.which("gnome-terminal", "xterm"):
            self.assertEqual(common.linux_terminal("GNOME"), ["/usr/bin/gnome-terminal", "--"])
        with self.which(), self.assertRaises(OSError):
            common.linux_terminal("")

    def test_the_window_stays_open_at_the_end(self):
        script = common.terminal_script(["claude"], "/tmp", {}, wait=True)
        self.assertIn("Press Enter", script)
        self.assertNotIn("Press Enter", common.terminal_script(["claude"], "/tmp", {}))

    def test_browser_for_pdfs(self):
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(review, "EDGE_CANDIDATES", []):
            with self.which("chromium"):
                self.assertEqual(review.find_edge(), "/usr/bin/chromium")
            with self.which():
                self.assertIsNone(review.find_edge())

    @unittest.skipUnless(ON_LINUX, "the Linux module is the one in use")
    def test_access_error_is_read_when_asked(self):
        from powerlab_assistant import kicad_window
        with mock.patch.object(linux, "access_error", "no bus"):
            self.assertEqual(kicad_window.window_access_error(), "no bus")


class InstallerTests(unittest.TestCase):
    def test_numba_pins_match_install_ps1(self):
        with open(os.path.join(ROOT, "tools", "pylib-linux.txt"), encoding="ascii") as f:
            pins = f.read()
        with open(os.path.join(ROOT, "install.ps1"), encoding="ascii") as f:
            windows = dict(re.findall(r'@\("(numba|llvmlite)", "([\d.]+)"', f.read()))
        self.assertEqual(dict(re.findall(r"^(\w+)==([\d.]+)", pins, re.M)), windows)
        # CPython 3.10 to 3.14, on x86_64 and aarch64
        self.assertEqual(len(set(re.findall(r"--hash=sha256:([0-9a-f]{64})", pins))), 20)

    @unittest.skipIf(os.name == "nt", "bash")
    def test_uninstaller_syntax(self):
        subprocess.run(["bash", "-n", os.path.join(ROOT, "uninstall.sh")], check=True)


if __name__ == "__main__":
    unittest.main()
