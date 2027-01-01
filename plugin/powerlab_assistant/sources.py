"""Where the panel gets its KiCad context from.

KiCadSource serves both editors from the one standalone panel, talking to KiCad over its
IPC API (Preferences > Plugins > Enable KiCad API).
"""

import glob
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field

from . import config, instances, kicad_window
from .library import library_context


@dataclass
class Snapshot:
    cwd: str
    chips: list
    context: str  # static facts, sent as an appended system prompt
    state: str  # live selection, attached to each message
    watch: list = field(default_factory=list)  # files whose on-disk changes need a reload


RESTART_HINT = ("This KiCad was started while another KiCad was open, so KiCad gave it no "
                "connection of its own (a KiCad bug on Windows). Save your work, close this KiCad "
                "and start it again; the other one can stay open. KiCads started from now on get "
                "their own connection.")


BUSY_HINT = ("KiCad didn't answer for several seconds. It is probably busy: a dialog is open, "
             "it is saving or filling zones, or a tool is running. Close any dialog in KiCad, "
             "wait a moment, then send again.")


def unreachable_hint(processes, shared_by=0, answered=False):
    """Why KiCad's API may not answer, from [(pid, has_visible_window)] of kicad.exe (issue #7).

    A KiCad that got stuck while closing keeps running without a window and holds KiCad's
    API connection, so the KiCad the user is working in can't open its own. shared_by: another
    KiCad holding the connection this one should have had (see instances.py). answered: this
    KiCad's API has answered the panel before, so it is on and KiCad is only busy (#124)."""
    if shared_by and any(pid == shared_by and visible for pid, visible in processes):
        return RESTART_HINT
    stale = [pid for pid, visible in processes if not visible]
    if len(processes) > 1 and stale:
        where = ("Activity Monitor (search for kicad, that process ID, then Quit > Force Quit)"
                 if config.IS_MAC else "Task Manager > Details > kicad.exe (that process ID)"
                 if config.IS_WINDOWS else "your system monitor, or with `kill` in a terminal (that process ID)")
        return (f"KiCad isn't answering because another KiCad is still running in the background "
                f"without a window (process {', '.join(map(str, stale))}) and is holding KiCad's "
                f"connection. End it in {where}, then restart KiCad.")
    if not processes:
        return "KiCad isn't running. Start KiCad and open the schematic or the board, then try again."
    if answered:
        return BUSY_HINT
    return ("Can't reach KiCad. Turn on Preferences > Plugins > Enable KiCad API, then restart "
            "KiCad and reopen the panel.")


def unreachable_chip(processes, shared_by=0, answered=False):
    """The same diagnosis as unreachable_hint, short enough for the status chip."""
    if shared_by and any(pid == shared_by and visible for pid, visible in processes):
        return "Not connected: restart this KiCad (it started while another KiCad was open)"
    stale = [pid for pid, visible in processes if not visible]
    if len(processes) > 1 and stale:
        return f"Not connected: a stuck background KiCad (process {stale[0]}) is blocking it"
    if not processes:
        return "Not connected: KiCad isn't running"
    if answered:
        return "KiCad is busy (not answering right now)"
    return "Not connected to KiCad (is its API server on?)"


def short_list(names, limit=6):
    return ", ".join(names[:limit]) + (f" +{len(names) - limit}" if len(names) > limit else "")


def clipboard_sequence():
    """Changes whenever anything is copied (0 where it can't be read)."""
    sequence = getattr(kicad_window, "clipboard_sequence", None)
    return sequence() if sequence else 0


def read_clipboard_text():
    own = getattr(kicad_window, "clipboard_text", None)
    if own:  # macOS: safe off the GUI thread
        return own()
    import wx

    if not wx.TheClipboard.Open():
        return ""
    try:
        data = wx.TextDataObject()
        return data.GetText() if wx.TheClipboard.GetData(data) else ""
    finally:
        wx.TheClipboard.Close()


def parse_selection(text):
    """Symbols and labels in a KiCad schematic clipboard copy (power symbols skipped)."""
    parts = []
    for block in re.split(r"\n\s*\(symbol\s*\n?\s*\(lib_id", text)[1:]:
        ref = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', block)
        value = re.search(r'\(property\s+"Value"\s+"([^"]+)"', block)
        if ref and not ref.group(1).startswith("#"):
            parts.append(f"{ref.group(1)} ({value.group(1)})" if value else ref.group(1))
    labels = re.findall(r'\((?:label|global_label|hierarchical_label)\s+"([^"]+)"', text)
    sheets = re.findall(r'\(property\s+"Sheetname"\s+"([^"]+)"', text)
    return parts + [f"label {l}" for l in labels] + [f"sheet {s}" for s in sheets]


def is_kicad_schematic(text):
    return "(lib_id" in text or "(label" in text or "(wire" in text or "(kicad_sch" in text


EDITOR_TITLES = {"pcb": "PCB Editor", "schematic": "Schematic Editor",
                 "symbol": "Symbol Editor", "footprint": "Footprint Editor"}
LOCATE_TIMEOUT_MS = 5000
EDITOR_NAMES = {"pcb": "PCB editor", "schematic": "schematic editor",
                "symbol": "symbol editor", "footprint": "footprint editor"}
# KiCad 10 has toolbar room for plugin buttons only in the schematic and PCB editors
# (control.IPCPlugin), so the panel opened there follows the user into these two.
LIBRARY_EDITORS = {"symbol": ("sym-lib-table", "symbol", "schematic"),
                   "footprint": ("fp-lib-table", "footprint", "board")}


def library_item(title):
    """What a symbol or footprint editor's title says it shows, or None if nothing:
    '*Device:R [Read Only Library] — Symbol Editor' -> {item: 'Device:R', lib: 'Device',
    name: 'R', modified: True, tag: 'Read Only Library', copy: False}. 'R5 [from esp.kicad_pcb]'
    is a part's own copy from the board (or schematic): item is its reference. Every tag
    KiCad writes is in square brackets, so '[no symbol loaded]' reads as nothing in any language."""
    head = title.rsplit("—", 1)[0].strip() if "—" in title else title.strip()
    modified = head.startswith("*")
    head = head.lstrip("*").strip()
    tag = ""
    if head.endswith("]") and "[" in head:
        tag = head[head.rindex("[") + 1:-1]
        head = head[:head.rindex("[")].strip()
    if not head:
        return None
    copy = bool(tag) and tag.lower().startswith("from ")
    lib, _, name = head.partition(":") if not copy else ("", "", head)
    return {"item": head, "lib": lib if name else "", "name": name or head,
            "modified": modified, "tag": tag, "copy": copy}


def kicad_path_vars(project_dir=""):
    """KiCad's path variables: its own library folders, kicad_common.json's, the environment's."""
    found = {}
    share = os.path.join(os.path.dirname(config.kicad_bin()), "share", "kicad") if config.kicad_bin() else ""
    if config.IS_MAC and config.kicad_bin():  # KiCad.app/Contents/SharedSupport
        share = os.path.join(os.path.dirname(config.kicad_bin()), "SharedSupport")
    if share:
        for var, folder in (("SYMBOL_DIR", "symbols"), ("FOOTPRINT_DIR", "footprints"),
                            ("3DMODEL_DIR", "3dmodels")):
            found["KICAD10_" + var] = os.path.join(share, folder)
    try:
        with open(os.path.join(config.KICAD_CONFIG, "kicad_common.json"), encoding="utf-8") as f:
            found.update(json.load(f).get("environment", {}).get("vars", {}) or {})
    except (OSError, ValueError, AttributeError):
        pass
    found.update(os.environ)
    if project_dir:
        found["KIPRJMOD"] = project_dir
    return found


def library_file(table, nickname, project_dir=""):
    """Where a library nickname points: the project's table first, then KiCad's global one,
    and the tables they include (KiCad 10's global table names KiCad's own as type "Table").
    Path variables are filled in where they're known; None if no table names it."""
    variables = kicad_path_vars(project_dir)
    expand = lambda uri: re.sub(r"\$\{(\w+)\}", lambda m: variables.get(m.group(1), m.group(0)), uri)
    tables = ([os.path.join(project_dir, table)] if project_dir else []) + \
        [os.path.join(config.KICAD_CONFIG, table)]
    seen = set()
    while tables:
        path = tables.pop(0)
        if os.path.normcase(path) in seen:
            continue
        seen.add(os.path.normcase(path))
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        included = []
        for entry in re.split(r"\(lib\s", text)[1:]:
            name, kind, uri = (_table_field(entry, key) for key in ("name", "type", "uri"))
            if kind == "Table" and uri:
                included.append(os.path.normpath(expand(uri)))
            elif name == nickname and uri:
                full = expand(uri)
                return full if "${" in full else os.path.normpath(full)
        tables[:0] = included  # before the next top-level table, as KiCad nests them
    return None


def _table_field(entry, key):
    """A field of a library-table entry, quoted or not."""
    found = re.search(r'\(%s\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()"]+))\s*\)' % key, entry)
    return (found.group(1) if found.group(1) is not None else found.group(2)) if found else ""


def schematic_files(project_dir):
    return glob.glob(os.path.join(project_dir, "*.kicad_sch")) if project_dir else []


class KiCadSource:
    """The editors of one KiCad, for its panel: the toolbar button in the schematic or PCB
    editor shows or hides it, and it follows the user into the symbol and footprint editors
    (KiCad 10 has no plugin buttons there), whose window titles say what they show.

    The board and its selected footprints come from KiCad's API. KiCad 10's schematic API only
    reports which schematic is open (no selection, save or revert): the schematic selection is
    read by running the editor's Edit > Copy and parsing the clipboard, which is then restored,
    and save/revert go through its menu."""

    suggestions = [
        ("Start a new board from scratch", "I want to design a new board from scratch. "
         "Ask me the requirements first."),
        ("Create a symbol + footprint library for…", "Create a symbol and footprint library for "),
        ("Run ERC and summarize violations", "Run ERC on this schematic and summarize the violations"),
        ("Run DRC and summarize violations", "Run DRC on this board and summarize the violations"),
        ("Check the selected parts", "Check the selected parts against their datasheets"),
        ("Route the board", "Route this board"),
        ("Export Gerbers for PCBWay", "Export Gerbers and drill files for PCBWay"),
    ]

    pid = 0
    lock = threading.RLock()  # each instance gets its own in __init__

    def __init__(self, editor="schematic", pid=0):
        self.editor = editor  # the editor the user worked in last (a key of EDITOR_TITLES)
        self.pid = pid  # the KiCad process this panel belongs to; 0: whichever KiCad answers
        self.socket = None  # its API's ipc:// address, None while it has none
        self.token = None  # first connect: the token KiCad put in the launch environment
        self.down_until = 0.0
        self.answered = False  # KiCad's API has answered this panel at least once
        # On macOS the panel polls KiCad off the GUI thread; one call on the connection at a time.
        self.lock = threading.RLock()
        self.connect()
        self.clip_seq = clipboard_sequence()  # ignore whatever was copied before the panel opened
        self.selected = []  # in the schematic editor

    def connect(self):
        from kipy import KiCad

        name = f"powerlab-assistant-{os.getpid()}-{self.pid}"
        if self.pid:  # this KiCad's own API, never another KiCad's
            self.socket = instances.find_socket(self.pid, kicad_window.pipe_names(), kicad_window.pipe_server)
            # The launch token is the starting KiCad's; any KiCad accepts none.
            self.kicad = KiCad(socket_path=self.socket, client_name=name, kicad_token="",
                               timeout_ms=600) if self.socket else None
            return
        # Short timeout: these calls run on the panel's GUI thread.
        self.kicad = KiCad(client_name=name, kicad_token=self.token, timeout_ms=600)

    def api_env(self):
        """Environment for Claude, so the kicad MCP server edits this KiCad and no other."""
        if not self.pid:
            return {}
        # Without a connection, a socket nothing listens on: the tools then work on the files.
        return {"KICAD_API_SOCKET": self.socket or "ipc://" + instances.own_socket(self.pid),
                "KICAD_API_TOKEN": ""}

    def editor_window(self):
        return kicad_window.find_editor(pid=self.pid)

    def call(self, fn):
        """Run fn(kicad). After a KiCad restart the connection and its launch token are
        stale, so reconnect once with a fresh one; while KiCad is unreachable, fail fast
        for a few seconds instead of stalling the panel on every poll. KiCad's own errors
        (e.g. an editor that isn't open) are passed on as they are."""
        with self.lock:
            return self._call(fn)

    def _call(self, fn):
        from kipy.errors import ApiError

        if time.time() < self.down_until:
            raise ConnectionError("KiCad is not reachable")
        self.check_open()
        try:
            result = fn(self.connected())
        except ApiError:
            self.answered = True  # KiCad's own error is still an answer
            raise
        except Exception:
            self.check_open()
            self.token = ""
            self.connect()
            try:
                result = fn(self.connected())
            except ApiError:
                self.answered = True
                raise
            except Exception:
                self.down_until = time.time() + 5
                raise
        self.answered = True
        return result

    def check_open(self):
        """Never ask a KiCad that is closing: with its windows gone it no longer answers, and
        a request then keeps its process from ending. It stays behind without a window and
        holds the API connection the next KiCad needs."""
        if self.pid and not kicad_window.has_window(self.pid):
            raise ConnectionError("KiCad is closing")

    def retry_now(self):
        """Ask KiCad again on the next call, even within the few seconds a failed call marks
        it down for: a send must not fail on a background poll that timed out (#124)."""
        self.down_until = 0.0

    def connected(self):
        if self.kicad is None:
            raise ConnectionError("this KiCad has no API connection")
        return self.kicad

    def open_document(self, doc_type):
        """(file name, project folder or "") of the open document of that type, or None.
        KiCad answers "no handler" while that editor is closed."""
        from kipy.errors import ApiError

        try:
            docs = self.call(lambda k: k.get_open_documents(doc_type))
        except ApiError:
            return None
        if not docs:
            return None
        # Despite the name, board_filename holds the .kicad_sch file name for a schematic.
        return docs[0].board_filename, docs[0].project.path

    def board_selection(self):
        """References of the footprints selected in the PCB editor."""
        from kipy.board_types import FootprintInstance
        from kipy.errors import ApiError

        try:
            items = self.call(lambda k: k.get_board().get_selection())
        except ApiError:
            return []
        return sorted(i.reference_field.text.value for i in items if isinstance(i, FootprintInstance))

    def track_editor(self):
        """The editor the user is in: the KiCad editor window that last had the focus."""
        title = kicad_window.foreground_title(self.pid)
        for editor, kind in EDITOR_TITLES.items():
            if title.endswith(kind):
                self.editor = editor

    def project_dir(self, sch_name):
        """The API doesn't say where the schematic lives; KiCad's recent-projects list does."""
        try:
            with open(os.path.join(config.KICAD_CONFIG, "kicad.json"), encoding="utf-8") as f:
                history = json.load(f).get("system", {}).get("file_history", [])
        except (OSError, ValueError, KeyError):
            return None
        for pro in history:
            folder = os.path.dirname(pro)
            if os.path.isfile(os.path.join(folder, sch_name)):
                return folder
        return None

    def poll_clipboard(self):
        """A manual Ctrl+C in the schematic also counts as pointing at parts."""
        seq = clipboard_sequence()
        if seq == self.clip_seq:
            return
        self.clip_seq = seq
        text = read_clipboard_text()
        if is_kicad_schematic(text):
            self.selected = parse_selection(text)

    def capture_selection(self, owner, done):
        """Read the editor's current selection: Edit > Copy, parse the clipboard, then put
        the user's clipboard back. `owner` is a window of this process; calls done()."""
        import wx

        if not getattr(kicad_window, "DRIVES_COPY", True):  # macOS, Linux: the user's own copy only
            self.poll_clipboard()
            done()
            return
        hwnd = self.editor_window()
        if not hwnd:
            done()
            return
        saved = kicad_window.save_clipboard()
        before = clipboard_sequence()
        if not kicad_window.menu_command(hwnd, "Edit", "Copy"):
            done()
            return
        deadline = time.time() + 1.0

        def check():
            if clipboard_sequence() != before:
                text = read_clipboard_text()
                self.selected = parse_selection(text) if is_kicad_schematic(text) else []
                kicad_window.restore_clipboard(saved, owner)
                self.clip_seq = clipboard_sequence()  # our restore isn't a user copy
                done()
            elif time.time() < deadline:
                wx.CallLater(40, check)
            else:
                self.selected = []  # nothing selected: Copy left the clipboard alone
                done()

        wx.CallLater(40, check)


    def library_editors(self):
        """{"symbol"/"footprint": what it shows (library_item), {} when nothing} for each of
        this KiCad's library editors that is open."""
        found = {}
        for editor in LIBRARY_EDITORS:
            window = kicad_window.find_editor(EDITOR_TITLES[editor], pid=self.pid)
            if window:
                found[editor] = library_item(kicad_window.window_text(window)) or {}
        return found

    def manager_project(self):
        """The .kicad_pro of the project manager's open project (its window title is
        '<project> — KiCad 10.0'), from KiCad's recent-projects list; "" if unknown."""
        window = kicad_window.find_editor("KiCad 10.0", pid=self.pid)
        name = kicad_window.window_text(window).rsplit(" — ", 1)[0].lstrip("*").strip() if window else ""
        if not name:
            return ""
        try:
            with open(os.path.join(config.KICAD_CONFIG, "kicad.json"), encoding="utf-8") as f:
                history = json.load(f).get("system", {}).get("file_history", [])
        except (OSError, ValueError, KeyError, AttributeError):
            return ""
        for pro in history:
            if os.path.splitext(os.path.basename(pro))[0] == name and os.path.isfile(pro):
                return pro
        return ""

    def library_state(self, editor, item, project_dir):
        """One line of message state about a symbol or footprint editor."""
        table, kind, origin = LIBRARY_EDITORS[editor]
        name = EDITOR_NAMES[editor].capitalize()
        if not item:
            return f"{name}: open, no {kind} loaded"
        unsaved = ", with unsaved changes" if item["modified"] else ""
        if item["copy"]:
            return (f"{name}: editing {item['item']}'s own {kind}, opened from the {origin} "
                    f"(saving it there updates the {origin} only, not a library){unsaved}")
        if not item["lib"]:
            return f"{name}: new {kind} {item['item']}, not saved to a library yet{unsaved}"
        path = library_file(table, item["lib"], project_dir)
        where = f"library file {path}" if path else f"library {item['lib']} (not in the {table}s)"
        read_only = ", read-only library" if item["tag"] else ""
        return f"{name}: editing {item['item']} from {where}{read_only}{unsaved}"

    def snapshot(self):
        from kipy.proto.common.types.base_types_pb2 import DocumentType

        self.track_editor()
        board = self.open_document(DocumentType.DOCTYPE_PCB)
        sch = self.open_document(DocumentType.DOCTYPE_SCHEMATIC)
        libs = self.library_editors()
        if not board and not sch and not libs:
            return Snapshot(os.path.expanduser("~"), ["No schematic or board open"],
                            "You were launched from KiCad, but no schematic or board is open.",
                            "No schematic or board open")
        if self.editor not in libs and (self.editor in LIBRARY_EDITORS or not board and not sch):
            # that library editor closed since, or only library editors are open
            self.editor = "pcb" if board else "schematic" if sch else next(iter(libs))
        pro = "" if board or sch else self.manager_project()  # only a library editor is open
        doc = board or sch or (os.path.basename(pro), os.path.dirname(pro))
        project_dir = doc[1] or (self.project_dir(sch[0]) if sch else None) or ""
        stem = os.path.splitext(doc[0])[0]
        board_path = os.path.join(project_dir, board[0] if board else stem + ".kicad_pcb")
        sch_path = os.path.join(project_dir, sch[0] if sch else stem + ".kicad_sch")
        footprints = self.board_selection() if board else []
        sheet = ""
        if sch:
            self.poll_clipboard()
            hwnd = self.editor_window()
            sheet = kicad_window.current_sheet(hwnd) if hwnd else ""

        if self.editor in LIBRARY_EDITORS:
            item = libs[self.editor]
            chips, selected = [f"{LIBRARY_EDITORS[self.editor][1].capitalize()}: {item['item']}"
                               if item else EDITOR_TITLES[self.editor]], []
        elif self.editor == "pcb" and board or not sch:
            chips, selected = [board[0] if board else EDITOR_TITLES["pcb"]], footprints
        else:
            chips, selected = [f"Sheet: {sheet.split('/')[-1]}" if sheet else sch[0]], \
                [p.split(" (")[0] for p in self.selected]
        if selected:
            chips.append("Selected: " + short_list(selected))

        context = ["You were launched from KiCad. This one panel serves the PCB editor, the "
                   "schematic editor, and the symbol and footprint editors."]
        if project_dir:
            context.append(f"KiCad project folder: {project_dir}")
            if sch or os.path.isfile(sch_path):
                context.append(f"Root schematic: {sch_path}")
            if board or os.path.isfile(board_path):
                context.append(f"Board file: {board_path}")
        context += [
            "Use the kicad MCP tools to inspect or edit the schematic, the board and libraries. "
            "Schematic edits are written to the .kicad_sch files. Board tools edit the open board "
            "live in the PCB editor.",
            "The message state says which editor the user is working in, which editors are open, "
            "the sheet shown in the schematic editor and what is selected in each editor (the "
            + ("schematic selection is read via the editor's Edit > Copy)."
               if getattr(kicad_window, "DRIVES_COPY", True) else
               "schematic selection is what the user last copied with "
               + ("Cmd+C" if config.IS_MAC else "Ctrl+C") + " in the schematic editor; ask them to select and copy parts if it matters)."),
        ]
        if libs:
            context.append(
                "The symbol and footprint editors have no API in KiCad 10: change symbols and "
                "footprints in their library files (.kicad_sym, or .kicad_mod in a .pretty folder) "
                "with the kicad MCP tools. These editors show their own copy of the part: before "
                "changing a part the user has open with unsaved changes, ask them to save it in "
                "the editor first, or their next save there overwrites your change; afterwards, "
                "tell them to open the part again if the editor doesn't show the change yet. A "
                "part opened from the schematic or board is that placed part's own copy: changing "
                "its library doesn't change the placed part until it is updated from the library.")
        context.append(library_context())
        state = [f"The user is working in the {EDITOR_NAMES[self.editor]}."]
        if board:
            state += [f"PCB editor: board {board[0]}",
                      "Selected footprints in the PCB editor: " + (", ".join(footprints) or "none")]
        else:
            state.append("PCB editor: not open")
        if sch:
            state += [f"Schematic editor: root {sch[0]}, showing sheet {sheet or 'unknown'}",
                      "Selected in the schematic editor: " + (", ".join(self.selected) or "nothing")]
        else:
            state.append("Schematic editor: not open")
        state += [self.library_state(editor, item, project_dir) for editor, item in libs.items()]
        watch = schematic_files(project_dir) + ([board_path] if project_dir and os.path.isfile(board_path) else [])
        return Snapshot(
            cwd=project_dir or os.path.expanduser("~"),
            chips=chips,
            context="\n".join(filter(None, context)),
            state="\n".join(state),
            watch=watch,
        )

    # ---- driving the schematic editor window (no API for these in KiCad 10) ----

    def schematic_open(self):
        return bool(self.editor_window())

    def unsaved(self):
        hwnd = self.editor_window()
        return bool(hwnd and kicad_window.is_dirty(hwnd))

    def save(self):
        hwnd = self.editor_window()
        return bool(hwnd and kicad_window.menu_command(hwnd, "File", "Save"))

    def reload(self, done):
        """File > Revert in the editor, then confirm KiCad's dialog. Calls done(ok)."""
        import wx

        hwnd = self.editor_window()
        if not hwnd or not kicad_window.menu_command(hwnd, "File", "Revert"):
            done(False)
            return
        pid, tries = kicad_window.window_pid(hwnd), [0]

        def confirm():
            if kicad_window.click_dialog_button(pid, {"Revert"}):
                done(True)
            elif tries[0] < 30:
                tries[0] += 1
                wx.CallLater(100, confirm)
            else:
                done(False)

        wx.CallLater(150, confirm)

    def locate(self, target):
        """Select what a `kicad:` link points at in the PCB editor and zoom to it. KiCad's
        cross-probing then shows the same parts and nets in the schematic editor.

        Runs off the GUI thread, on a connection of its own with a longer timeout (a net
        on a big board is many items). Returns (items selected, what wasn't found)."""
        from kipy import KiCad

        from .review import parse_location, pick_items

        where = parse_location(target)
        name = f"powerlab-assistant-locate-{os.getpid()}"
        if self.pid:
            if not self.socket:
                raise ConnectionError("this KiCad has no API connection")
            kicad = KiCad(socket_path=self.socket, client_name=name, kicad_token="",
                          timeout_ms=LOCATE_TIMEOUT_MS)
        else:
            kicad = KiCad(client_name=name, kicad_token=self.token, timeout_ms=LOCATE_TIMEOUT_MS)
        board = kicad.get_board()
        nets = bool(where["nets"])
        items, missing, small = pick_items(
            where, board.get_footprints(),
            board.get_tracks() if nets or where["areas"] else [],
            board.get_vias() if nets or where["areas"] else [],
            board.get_pads() if nets else [])
        kicad.run_action("pcbnew.EditorControl.clearHighlight")
        board.clear_selection()
        if not items:
            return 0, missing
        board.add_to_selection(items)
        kicad.run_action("common.Control.zoomFitSelection")
        if small:
            kicad.run_action("common.Control.zoomOutCenter")
        if nets:
            kicad.run_action("pcbnew.EditorControl.highlightNetSelection")  # dims the rest
        return len(items), missing

    def show_pcb_editor(self):
        hwnd = kicad_window.find_editor("PCB Editor", pid=self.pid)
        if hwnd:
            kicad_window.bring_to_front(hwnd)

    def kicad_version(self):
        try:
            return str(self.call(lambda k: k.get_version()))
        except Exception:
            return ""

    def shared_by(self):
        if not self.pid:
            return 0
        return instances.shared_holder(self.pid, kicad_window.pipe_names(), kicad_window.pipe_server)

    def unreachable_reason(self):
        return unreachable_hint(kicad_window.kicad_processes(), self.shared_by(),
                                getattr(self, "answered", False))

    def unreachable_status(self):
        return unreachable_chip(kicad_window.kicad_processes(), self.shared_by(),
                                getattr(self, "answered", False))

    def window_access(self):
        """Why the editor windows can't be driven ("" when they can): on macOS, a missing
        Accessibility permission; on Linux, missing accessibility bindings."""
        return kicad_window.window_access_error()

    def process_summary(self):
        """For problem reports: how many kicad.exe run, and how many have no window."""
        procs = kicad_window.kicad_processes()
        return f"{len(procs)} running, {sum(1 for _, visible in procs if not visible)} without a window"

    def alive(self):
        try:
            self.call(lambda k: k.ping())
            return True
        except Exception:
            return False
