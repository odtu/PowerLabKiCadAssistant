"""The PowerLab Assistant panel: a WebView chat UI that runs Claude Code headlessly.

Each message runs `claude -p` in the project folder with the KiCad context attached.
One standalone window serves both the PCB and the schematic editor (KiCadSource).
"""

import base64
import json
import os
import re
import subprocess
import sys
import threading
import time

import wx
import wx.html2

from . import attachments, config, history, i18n, library, models, plan, report, review, sessions, updates, usage
from .common import CREATE_NO_WINDOW, find_gh, open_console, open_path, open_terminal, clean_env

# Tools Claude may use without asking. Headless runs can't show permission
# prompts, so anything else (including shell rm/del/mkdir) is denied.
ALLOWED_TOOLS = [
    "mcp__kicad", "Skill", "Read", "Glob", "Grep", "Edit", "Write", "WebSearch", "WebFetch",
    "PowerShell(kicad-cli:*)", "Bash(kicad-cli:*)",
    # Zip outputs for PCBWay (issue #24) with Windows' tar, create only. Compress-Archive
    # doesn't work: Claude Code blocks it as a file write unless all edits are auto-accepted,
    # which would also allow Remove-Item.
    "PowerShell(tar -a -cf:*)",
]
# The same on macOS and Linux, where Claude has the Bash tool and no PowerShell.
POSIX_ALLOWED_TOOLS = [
    "mcp__kicad", "Skill", "Read", "Glob", "Grep", "Edit", "Write", "WebSearch", "WebFetch",
    "Bash(kicad-cli:*)",
    # Zip outputs for PCBWay (issue #24): zip -j keeps only the file names, so the Gerbers
    # land at the zip's top level as PCBWay wants them.
    "Bash(zip -j:*)",
]
if not config.IS_WINDOWS:
    ALLOWED_TOOLS = POSIX_ALLOWED_TOOLS
# The PowerLab router (powerlab_route, router 2 since 1.3). False blocks its tools and Claude
# routes by hand; then also take PANEL_NOTE's routing question out and put "switched off"
# notes in the powerlab-autoroute skill (as in 1.2).
POWERLAB_ROUTER = True
# Tools Claude may not use: AskUserQuestion has no one to answer it (see <choices>), and
# routing is the PowerLab router's or by hand: the kicad MCP server's Freerouting tools
# are left out of the panel.
DISALLOWED_TOOLS = [
    "AskUserQuestion", "mcp__kicad__autoroute", "mcp__kicad__check_freerouting",
    "mcp__kicad__export_dsn", "mcp__kicad__import_ses",
] + ([] if POWERLAB_ROUTER else ["mcp__kicad__powerlab_route", "mcp__kicad__powerlab_route_status"])


def install_denies():
    """Edit rules that keep Claude out of the installed kicad MCP server (issue #73): when a
    tool misbehaved, it patched the server's files and tried to rebuild it. Claude Code
    matches Windows paths in POSIX form (C:\\Users -> /c/Users); // makes the rule absolute."""
    folder = config.mcp_path().replace("\\", "/").rstrip("/")
    if not folder:
        return []
    drive = re.match(r"([A-Za-z]):/(.*)", folder)
    if drive:
        folder = "/" + drive.group(1).lower() + "/" + drive.group(2)
    return ["Edit(/" + folder + "/**)"]

IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml"}
MAX_IMAGE_BYTES = 8 * 1024 * 1024
VIEWS_DIR = os.path.join(os.path.dirname(attachments.FOLDER), "views")  # board renders for review
LIBRARY_CHECK_EVERY = 10 * 60  # seconds between GitHub checks for library updates
# Claude Code's own file and search tools: a failed call there is Claude's slip (an Edit
# before its Read, a regex ripgrep can't parse), which it fixes in its next step. Shown in
# red, users reported them as faults (#74, #78); they show as retried, the error on hover.
OWN_TOOLS = {"Read", "Glob", "Grep", "Edit", "Write", "ToolSearch", "Skill"}
# Claude Code's permission check refusing a call the panel doesn't allow (a shell command
# other than kicad-cli or tar, e.g. git status, #109): the panel's rule working, not a fault.
REFUSED = re.compile(r"requires? approval|requested permissions to use|haven't granted it"
                     r"|Permission to use \S+.* has been denied", re.I)
# What Claude is doing, shown with a timer while it works: a long think shows no messages,
# and looked like a hang. Content blocks of the streamed reply -> the activity they show.
STREAM_ACTIVITY = {"thinking": "thinking", "redacted_thinking": "thinking", "text": "writing",
                   "tool_use": "preparing"}
ALIVE_EVERY = 3  # seconds; resend an unchanged activity this often, so the page knows Claude is alive
# Claude's thinking, readable: on these models the API leaves it out unless asked for a
# summary. Claude Code has no setting for that in headless runs, so it goes in the request
# body. Haiku 4.5 rejects it (no adaptive thinking); Fable 5.1 is untested.
THINKING_SUMMARIES = '{"thinking": {"type": "adaptive", "display": "summarized"}}'
SUMMARY_MODELS = ("opus", "sonnet")  # aliases (models.py)
LIVE_THOUGHT_CHARS = 1500  # the end of the thinking so far, shown while Claude thinks
# Resuming a session sends its whole conversation again with every message. A chat reopened
# later (its prompt cache long gone), or one past this size, continues in a new session that
# gets the user's prompts, Claude's last reply and the project (continue_note). Measured on two
# whole board designs (2027-01-01): finding its way back cost a new session 5-10% of the run,
# and carrying the old conversation on would have cost 1.5 to 5 times that.
FRESH_AFTER_TOKENS = 200_000
PROJECT_NOTES = ("design-requirements.md", os.path.join("placement", "block-plan.json"),
                 os.path.join("design-review", "design-review.md"))


def continue_note(events, earlier, cwd):
    """What Claude is told in a chat continued in a new session. It goes into the message, so
    it is part of the new conversation and the system prompt stays the same for every session."""
    first, skipped, last = history.carried_prompts(events)
    reply = history.last_reply(events)
    note = ["This message continues an earlier chat on this project in a new session, to save "
            "tokens: you don't have its conversation."]
    if first:
        note.append("The user's first message in that chat:\n" + first)
    if skipped:
        note.append(f"({skipped} later messages are left out here.)")
    note.append("The user's latest messages before this one, oldest first:\n"
                + ("\n".join(f"{i}. {p}" for i, p in enumerate(last, 1)) or "(none)"))
    if reply:
        note.append("Your last reply, which the user may be answering now:\n" + reply)
    found = [n for n in PROJECT_NOTES if os.path.isfile(os.path.join(cwd, n))]
    note.append("What those messages ask for still holds until it is done or the user changed "
                "it: the files and results to deliver, limits, and how they want to work. Before "
                "you call a job finished, go through them for anything still missing. Older "
                "messages may be about work that was finished long ago: don't do that again.")
    note.append("For where things stand, start from your last reply"
                + (" and " + ", ".join(found) if found else "") + ", then look at just the part of "
                "the board or schematic the new message needs, with the kicad tools. Then do what "
                "it asks. Don't tell the user you started afresh.")
    if earlier:
        note.append(f"Only if you still can't tell what the user means or how to continue, read "
                    f"the earlier chat (their prompts and your replies) in {earlier}.")
    return "\n\n<earlier_chat>\n" + "\n\n".join(note) + "\n</earlier_chat>"

PANEL_NOTE = (
    "You are running in a narrow command panel docked beside KiCad, one headless "
    "command at a time. Keep replies to a few short lines. You cannot ask for permission "
    "mid-run; if you need a decision from the user, stop and ask in your reply.\n"
    "The user watches you work and sees only your text and tool calls, not your thinking. "
    "So don't work through a big job (a review, a placement plan, a routing strategy) in one "
    "long silent think: go part by part, e.g. one block or group of parts at a time, and "
    "after each part write one short line of what you found or decided, like a designer "
    "talking through a review. Take as long as the design needs; just keep the user posted.\n"
    "Never run a script (python -c, node -e, a PowerShell pipeline) to read, parse or search "
    "files: the panel blocks it. When a tool's result is too big and is saved to a file, "
    "read that file with the Read tool in parts (offset and limit) or search it with Grep.\n"
    "The AskUserQuestion tool doesn't work here. Instead, when a question has a few clear "
    "answers, end your reply with a <choices> block: each question on a line of its own, "
    "followed by its 2-4 short options as '- ' lines, the one you recommend first, marked "
    "' (Recommended)'. The panel shows the options as buttons, adds an 'Other…' button with "
    "a text box to every question for the user's own answer, and sends the answers as their "
    "next message. So never add an 'Other' or 'I'll type it' option yourself, and don't also "
    "list the questions in the text above the block. Example:\n"
    "<choices>\nKeep 25.4 mm row spacing?\n- Yes, 25.4 mm (Recommended)\n- No, use 28 mm\n"
    "Mounting holes?\n- None\n- Four M3 holes\n</choices>\n"
    "This one panel serves both KiCad's PCB editor and its schematic editor: the toolbar "
    "button in either shows or hides it, and closing KiCad closes it; the chat is kept and "
    "continues when the panel is opened again on this project. Work on both the schematic and "
    "the board from here with the kicad MCP tools. Each message's <kicad_state> says which "
    "editor the user is working in and what is selected in each. The panel saves the schematic "
    "before each message and reloads it in the schematic editor after you change a sheet, so "
    "don't tell the user to save or revert the schematic. "
    "Never ask the user to close the PCB or schematic editor or KiCad. Board tools "
    "edit the open board live; after you change a file on disk, ask the user to use "
    "File > Revert instead.\n"
    "Some board tools (e.g. get_design_rules) only work on the saved board file. "
    "Before the first get_design_rules call in a chat, call open_board with the 'Board file' "
    "path above. If a tool still says \"No board is loaded\" while KiCad has the board open, "
    "call open_board with the 'Board file' path above, then retry the tool once. For tools "
    "that render the saved board, such as get_board_2d_view, always pass pcbPath: the "
    "'Board file' path.\n"
    "Images you open with the Read tool are shown to the user in the panel automatically, "
    "so never try to open them in another program.\n"
    "Save tokens: every step re-sends the whole conversation, and everything you read stays "
    "in it until the chat ends. So:\n"
    "- Batch: wire a sheet with the batch tools (batch_connect, batch_add_and_connect, "
    "batch_add_components, batch_add_no_connects), a whole block per call, never one "
    "add_schematic_wire or label call per wire; move parts with batch_move_components, not "
    "one move_component per part.\n"
    "- PDFs, datasheets and the user's own documents alike: never Read their pages, which "
    "come in as page images. Use read_datasheet with pdf: map first, then text of only the "
    "pages you need; render just the figure or table you must see, as a clip. Write what you "
    "take from a document into the project (a board's requirements go in "
    "design-requirements.md) and use that later instead of reading the PDF again.\n"
    "- Render the schematic or board only to check a step: a region "
    "(get_schematic_view_region, get_board_2d_view with region) rather than a whole sheet, "
    "and keep views small.\n"
    "- Ask tools for what you need (a region, a net, a filter) instead of listing the whole "
    "board again.\n"
    "When you name parts, nets or places on the board, make them links the user can click "
    "to see them in KiCad: [U6 and Q2](kicad:refs=U6,Q2), [the GLC track](kicad:net=GLC), "
    "or a spot in mm, [here](kicad:at=120.5,80.2). The panel selects them in the PCB editor "
    "and zooms there; the schematic editor follows.\n"
    "kicad-cli is already on PATH. Run it by name as a single plain command, e.g. "
    "`kicad-cli sch export pdf -o out.pdf design.kicad_sch` - never locate it first, and never "
    "use variables, `&`, `;`, pipes or its full path: the panel only allows a plain "
    "`kicad-cli ...` command and blocks everything else. It creates missing output folders "
    "itself. Write outputs inside the project folder. A command with a variable in braces is "
    "blocked, so make a BOM with the kicad tool export_sch_bom instead (its fields "
    "take KiCad's ${QUANTITY}, ${DNP} and the like as written), never "
    "`kicad-cli sch export bom`.\n"
    "To zip outputs (e.g. Gerbers and drill files for PCBWay), run one plain command with the "
    "PowerShell tool: `tar -a -cf fab\\gerbers.zip -C fab\\gerbers *` (the zip first, then -C "
    "and the folder whose files go in). It is the only other shell command the panel allows; "
    "Compress-Archive is blocked, and so are git, ls, dir and every other command: look at "
    "files with Glob, Grep and Read instead.\n"
    "To give the user a document as a PDF (a report, notes, a parts list, a summary), write "
    "it in Markdown to documents\\<name>.md in the project folder (headings, lists, tables, "
    "bold, links; images on a line of their own as ![caption](relative/path.png)). When your "
    "reply ends, the panel shows it in the chat and prints documents\\<name>.pdf next to it. "
    "Never try to run Edge, Word, a browser or a converter yourself, and don't write HTML for "
    "it: the panel blocks them. For a Word file, give the PDF: Word opens it (File > Open) "
    "and saves it as .docx.\n"
    "Read, list and search files only with the Read, Grep and Glob tools, never with shell "
    "commands such as cd, grep, cat, ls, dir or Select-String: the panel blocks them. "
    "Grep uses ripgrep's regex syntax: no look-ahead, look-behind or backreferences "
    "(e.g. (?!...)), which it rejects; search more broadly and pick lines from the results.\n"
    "Each message ends with a <kicad_state> block giving the live KiCad selection at the "
    "moment it was sent. Words like 'this', 'that', 'it' or 'selected' refer to that selection. "
    "It is for you only: never repeat it in your reply. "
    "Change designs only through the kicad MCP tools (board tools edit KiCad live when its "
    "API server is on); never hand-edit .kicad_pcb or .kicad_sch files. Never delete files or "
    "folders unless the user names them explicitly; if a request is ambiguous, ask.\n"
    "The kicad MCP server, this panel and the powerlab skills are installed parts of the "
    "assistant: never edit, rebuild or reinstall them (no npm, node, pip or git; the panel "
    "blocks them). If a kicad tool fails or gives a wrong result, get the job done with other "
    "tools if you can, and tell the user to send it with the panel's Report a problem button.\n"
    "For any schematic or PCB design, placement, routing, design-rule or review work, load "
    "the powerlab-pcb-design-rules skill first, read the part files its index names for the "
    "task, and follow them.\n"
    "When the user starts a new board, schematic or project from scratch, load the "
    "powerlab-board-requirements skill and agree the requirements with them before creating "
    "anything. If the project folder has a design-requirements.md, read it before design work "
    "and keep to it.\n"
    "For any placement or routing work, also load the powerlab-visual-review skill: render the "
    "board and look at it after every step, fix what you see, and show the user the views. "
    "Save renders in the views folder named below (kicad-cli may write there too).\n"
    "Placement: when the user asks to place parts or do the placement, load the "
    "powerlab-placement skill. Its first step is a block plan drawn on the outline, which "
    "the user agrees before you place any part.\n"
    "Routing: when the user asks to route the board or some nets, load the powerlab-autoroute "
    "skill. Its first step is one question with <choices>: by hand, or with the PowerLab "
    "router (recommended: it routes the board from a routing plan you show the user first, "
    "then you route what it left by hand). Freerouting isn't available in the panel; never "
    "offer it. Routing by hand means "
    "you draw the tracks and vias with the kicad tools (route_trace, route_pad_to_pad, "
    "add_via), following the lab rules.\n"
    "When you finish a placement or routing task, or the user asks for a review, load the "
    "powerlab-design-review skill and follow it: review the board, fix what you can and check "
    "again until nothing you can fix is left, then write the final review to "
    "design-review\\design-review.md in the project folder. The panel shows it to the user "
    "and saves it as a PDF. After routing, do this right away without asking first; only "
    "then ask the user to look at the board and the review.\n"
    "For any question about a part's ratings, pins, curves, package or reference circuit, "
    "and to check a symbol or footprint against its datasheet, load the "
    "powerlab-datasheet-lookup skill: fetch_datasheet gets the PDF into the user's datasheet "
    "library (from the maker, else LCSC's copy with its date, else through the user's browser), "
    "and read_datasheet reads it. Never quote a spec from memory.\n"
    "To find, choose, compare or replace a part, load the powerlab-component-research skill: "
    "the lab library first, then search_lcsc_catalog and the distributors (digikey_search_parts, "
    "mouser_search_parts, farnell_search_parts), every shortlisted part checked in its datasheet.\n"
    "You can make mistakes: for anything that ends up in hardware (footprints, pinouts, "
    "ratings, design rules), say what the user should double-check against the datasheet."
)

# Model picker: (id passed to --model, menu label, short button label, hint).
# "" means Claude Code's own default.
# Claude Code's family aliases: each runs the newest model of its family (models.py), and the
# picker shows the version it last reported ("Opus 5.5"), else the family name below.
MODELS = [
    ("opus", "Opus", "Opus", "Most capable for complex work (panel default)"),
    ("sonnet", "Sonnet", "Sonnet", "Fast and capable for everyday tasks"),
    ("haiku", "Haiku", "Haiku", "Fastest for quick answers"),
    ("fable", "Fable", "Fable", "May need usage credits on your account"),
    ("", "Claude Code default", "Default model", "Whatever Claude Code itself is set to"),
]
# PANEL_NOTE is written for Windows (the PowerShell tool, backslash paths). Elsewhere Claude
# has the Bash tool and forward slashes; these turn it into that.
POSIX_NOTE = [
    ("a PowerShell pipeline", "a shell pipeline"),
    ("PowerShell tool: `tar -a -cf fab\\gerbers.zip -C fab\\gerbers *` (the zip first, then -C "
     "and the folder whose files go in)",
     "Bash tool: `zip -j fab/gerbers.zip fab/gerbers/*` (the zip first, then the files that "
     "go in)"),
    ("Compress-Archive is blocked, and so are git, ls, dir and every other command",
     "git, ls, cat and every other command are blocked"),
    ("Select-String", "find"),
    ("\\", "/"),
]


def bring_app_forward():
    """macOS: make this process the active app, as a click on its window would."""
    try:
        subprocess.Popen(["osascript", "-e", 'tell application "System Events" to set frontmost of '
                          f'(first process whose unix id is {os.getpid()}) to true'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def web_backend():
    """WebView2 (Edge) on Windows; the system's WebKit on macOS and Linux (WebKitGTK)."""
    return wx.html2.WebViewBackendEdge if config.IS_WINDOWS else wx.html2.WebViewBackendDefault


def platform_note(note, windows=config.IS_WINDOWS):
    """PANEL_NOTE for this platform's shell and paths."""
    if windows:
        return note
    for old, new in POSIX_NOTE:
        note = note.replace(old, new)
    return note


PANEL_NOTE = platform_note(PANEL_NOTE)

# macOS reads KiCad's windows through the Accessibility API or AppleScript; the context poll
# runs off the GUI thread there. Windows keeps its (fast, Win32) poll on the GUI thread, and
# so does Linux: AT-SPI answers in a few ms and isn't thread-safe.
POLL_IN_BACKGROUND = config.IS_MAC

# A send that finds KiCad not answering asks again for this long (seconds) before it gives up:
# KiCad is often only busy for a moment (saving, filling zones, a dialog), #124.
KICAD_WAIT = 8
KICAD_WAIT_STEP_MS = 500

DEFAULT_MODEL = "opus"
DEFAULT_EFFORT = "high"  # --effort; settings.json "efforts" (per model) or "effort" overrides
EFFORTS = ("low", "medium", "high", "xhigh", "max")
NO_EFFORT = {"claude-haiku-4-5-20251001"}  # Haiku 4.5 has no effort setting: the API refuses it


def model_efforts(model):
    """The effort levels a model id takes (none for Haiku 4.5)."""
    return () if model in NO_EFFORT else EFFORTS


def model_items(resolved):
    """The picker's entries: the alias, its name with the version it runs, its efforts."""
    return [{"id": i, "label": models.label(i, resolved) if i else l,
             "short": models.label(i, resolved) if i else s, "hint": h,
             "efforts": list(model_efforts(models.resolve(i, resolved) or i))}
            for i, l, s, h in MODELS]
HTML_PATH = os.path.join(os.path.dirname(__file__), "panel.html")
DETAIL_KEYS = ("name", "symbol_name", "footprint_name", "library", "reference", "net",
               "file_path", "path", "pattern", "query", "url", "command")
BOARD_CHANGED = ("Board changed on disk. Use File → Revert in KiCad to load it "
                 "(unsaved KiCad edits will be lost).")


def kicad_has_board_file(tool, content):
    """Whether a kicad tool's result says KiCad's open board now matches the board file: KiCad
    saved it itself (save_board, live), or saved, had the file edited and reloaded it (a
    live-via-file command's liveNote). After that, the file changing isn't news to KiCad."""
    if isinstance(content, list):
        content = "".join(b.get("text", "") for b in content if isinstance(b, dict))
    try:
        result = json.loads(content) if isinstance(content, str) else None
    except ValueError:
        return False
    if not isinstance(result, dict) or not result.get("success") or result.get("_realtime") is not True:
        return False
    if any("did not reload" in str(w) for w in result.get("warnings") or []):
        return False
    return tool == "mcp__kicad__save_board" or bool(result.get("liveNote"))


SCHEMATIC_CHANGED = ("Claude changed the schematic, but you have unsaved edits in KiCad, so it "
                     "wasn't reloaded automatically. Reloading drops those edits.")

_live_panel = None  # the panel that receives reports of this plugin's own exceptions


STATE_BLOCK = re.compile(r"\s*<(kicad_state|earlier_chat)>.*?(</\1>|$)", re.S)


def strip_state(text):
    """Claude sometimes echoes the message's <kicad_state> block; don't show it."""
    return STATE_BLOCK.sub("", text).strip()


CHOICES_BLOCK = re.compile(r"\s*<choices>(.*?)(</choices>|$)", re.S)
MAX_OPTIONS = 6


def split_choices(text):
    """(text, questions): Claude's <choices> block (see PANEL_NOTE) becomes answer buttons.

    Each question is {"question": str, "options": [str, ...]}; questions without options
    are dropped."""
    questions = []
    for block in CHOICES_BLOCK.findall(text):
        for line in block[0].splitlines():
            line = line.strip()
            option = re.match(r"^[-*•]\s+(.+)", line)
            if option and questions and len(questions[-1]["options"]) < MAX_OPTIONS:
                questions[-1]["options"].append(option.group(1).strip())
            elif line and not option:
                questions.append({"question": re.sub(r"^\d+[.)]\s*", "", line), "options": []})
    return CHOICES_BLOCK.sub("", text).strip(), [q for q in questions if q["options"]]


NOT_SIGNED_IN = "Claude Code isn't signed in yet."
SIGN_IN_EXPIRED = ("Claude Code's sign-in has expired. Click Sign in, type /login in the window "
                   "that opens, then send your message again.")
EXPIRED_ERRORS = ("Failed to authenticate", "Please run /login", "OAuth session expired",
                  "OAuth token has expired", "OAuth token revoked", "authentication_error")


def sign_in_note(text):
    """The note for Claude Code's sign-in errors (none signed in, or the sign-in expired and
    couldn't be refreshed), or None for any other text."""
    text = str(text or "")
    if "Not logged in" in text:
        return NOT_SIGNED_IN
    if any(s in text for s in EXPIRED_ERRORS):
        return SIGN_IN_EXPIRED
    return None


def describe_tool(name, args):
    if name.startswith("mcp__kicad__"):
        name = name[len("mcp__kicad__"):].replace("_", " ").capitalize()
    detail = ""
    if isinstance(args, dict):
        for key in DETAIL_KEYS:
            if args.get(key):
                detail = str(args[key])
                if key in ("file_path", "path"):
                    detail = os.path.basename(detail.rstrip("\\/")) or detail
                break
    return name, detail[:120]


def tool_kind(name):
    """Tool name for the anonymous event log (no arguments)."""
    return name.replace("mcp__kicad__", "kicad:")


def views_note():
    """Tell Claude where board renders go (a private temp folder, cleaned after a week)."""
    os.makedirs(VIEWS_DIR, exist_ok=True)
    return f"\nViews folder for board renders: {VIEWS_DIR}\n"


def install_excepthook():
    """Offer a report for exceptions raised by this plugin; leave others to KiCad."""
    previous = sys.excepthook
    if getattr(previous, "_powerlab", False):
        return

    def hook(exc_type, exc, tb):
        frames = []
        t = tb
        while t:
            frames.append(t.tb_frame.f_code.co_filename)
            t = t.tb_next
        if any(f.startswith(report.PLUGIN_DIR) for f in frames) and _live_panel:
            detail = report.plugin_traceback(exc_type, exc, tb)
            wx.CallAfter(_live_panel.safe, _live_panel.problem, "error",
                         "Something went wrong in the panel.", "panel exception", detail)
        previous(exc_type, exc, tb)

    hook._powerlab = True
    sys.excepthook = hook


class CardWindow(wx.Frame):
    """A block plan or design review in a window of its own, for more room than its tab in
    the panel has. It runs the panel's own page with only the card, and passes the card's
    clicks (locate in KiCad, drag a block, open a file, send moves) to the panel."""

    FORWARD = ("open", "locate", "plan_move", "send")  # what the card may ask the panel for
    FOLLOW = ("busy", "plan", "plan_update", "review")  # panel events the card keeps up with

    def __init__(self, panel, kind, path):
        title = {"plan": "Block plan", "review": "Design review"}[kind]
        if kind == "review" and review.is_document(path):
            title = os.path.basename(path)
        super().__init__(panel, title=f"{title} — PowerLab Assistant",
                         style=wx.DEFAULT_FRAME_STYLE | wx.FRAME_FLOAT_ON_PARENT)
        self.panel, self.kind, self.path = panel, kind, path
        self.ready, self.pending = False, []
        self.web = wx.html2.WebView.New(self, backend=web_backend())
        self.web.AddScriptMessageHandler("wx")
        self.web.EnableAccessToDevTools(False)
        self.web.Bind(wx.html2.EVT_WEBVIEW_SCRIPT_MESSAGE_RECEIVED, self.on_message)
        self.web.Bind(wx.html2.EVT_WEBVIEW_NAVIGATING, panel.on_navigating)
        self.web.Bind(wx.html2.EVT_WEBVIEW_NEWWINDOW, panel.on_new_window)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        with open(HTML_PATH, encoding="utf-8") as f:
            self.web.SetPage(f.read().replace("<body>", '<body class="window">', 1), "")
        # Beside the panel, as big as the display allows.
        index = wx.Display.GetFromWindow(panel)
        area = wx.Display(max(index, 0)).GetClientArea()
        width = min(area.width - 80, 760 if kind == "plan" else 820)
        height = min(area.height - 80, 760 if kind == "plan" else 900)
        x = max(area.left + 20, panel.GetPosition().x - width - 12)
        self.SetSize(width, height)
        self.SetPosition((x, area.top + max(20, (area.height - height) // 2)))

    def card(self):
        if self.kind == "plan":
            return dict(plan.card(self.path), kind="plan")
        stem = os.path.splitext(self.path)[0]
        files = {k: stem + "." + k for k in ("pdf", "html") if os.path.isfile(stem + "." + k)}
        return dict(review.card(self.path), kind="review", **files)

    def send(self, data):
        if self.ready:
            self.web.RunScriptAsync(f"app.event({json.dumps(data)})")
        else:
            self.pending.append(data)

    def follow(self, data):
        """A panel event: the busy state, or this card's file written again or moved."""
        if data["kind"] not in self.FOLLOW:
            return
        if data["kind"] != "busy" and os.path.normcase(str(data.get("path", ""))) != os.path.normcase(self.path):
            return
        if data["kind"] == "review" and "body" not in data:
            data = self.card()
        self.send(data)

    def on_message(self, evt):
        try:
            msg = json.loads(evt.GetString())
        except ValueError:
            return
        kind = msg.get("type")
        if kind == "ready":
            self.ready = True
            try:
                card = self.card()
            except Exception as e:  # a bad file never breaks the window
                card = {"kind": self.kind, "path": self.path, "error": f"It can't be shown: {e}"}
            first = [i18n.page_event(self.panel.lang), {"kind": "busy", "value": bool(self.panel.proc)}, card]
            for data in first + self.pending:
                self.web.RunScriptAsync(f"app.event({json.dumps(data)})")
            self.pending = []
        elif kind in self.FORWARD:
            getattr(self.panel, "msg_" + kind)(msg)
            if kind == "send":
                self.panel.present()  # Claude's answer is in the chat

    def on_close(self, evt):
        self.panel.card_windows.pop((self.kind, os.path.normcase(self.path)), None)
        self.Destroy()


class ClaudePanel(wx.Frame):
    def present(self):
        if self.dock and self.settings.get("docked", True) and not self.dock.on:
            self.set_docked(True)
        self.Show()
        self.Raise()
        if config.IS_MAC:  # started in the background by KiCad's button: come to the front
            self.RequestUserAttention(wx.USER_ATTENTION_INFO)
            wx.GetApp().SetTopWindow(self)
            bring_app_forward()
        self.web.SetFocus()

    def __init__(self, claude, source):
        global _live_panel
        # A window of its own (not KiCad's), so it floats over both editors. Not a tool window
        # on macOS: there that's a panel that hides whenever its app isn't the active one, and
        # the panel's app is in the background while the user works in KiCad.
        # Kept above other windows only while the pin in the header is on (settings "on_top";
        # on by default on Windows, as before, off on macOS, where a floating window covered
        # every other app too).
        on_top = config.settings().get("on_top", config.IS_WINDOWS)
        style = wx.DEFAULT_FRAME_STYLE | (wx.STAY_ON_TOP if on_top else 0) \
            | (wx.FRAME_TOOL_WINDOW if config.IS_WINDOWS else 0)
        super().__init__(None, title="PowerLab Assistant", style=style)
        self.claude = claude
        self.source = source
        self.proc = None
        self.session_id = None
        self.chat_cwd = None  # project folder of the chat shown (one saved chat per project)
        self.events = []  # the chat's messages, saved so they come back after a restart
        self.retry = None  # (text, files) of the last message sent into a resumed session
        self.stale_session = False
        self.fresh = False  # the next message continues the chat in a new session (continue_note)
        self.watched = {}
        self.kicad_tools = {}  # tool id -> name, for kicad tools of this run (board_synced)
        self.started = 0.0
        self.last_text = ""
        self.got_result = False
        self.signed_out = False  # the sign-in note was shown for this message
        self.held_text = ""
        self.attached = []  # files attached to the next message
        self.limits = []  # plan limits from Claude Code's last rate_limit_event
        self.capturing = False
        self.sending = False
        self.settings = config.settings()
        if models.forget_versions(self.settings, config.VERSION):
            config.save_settings(self.settings)
        self.lang = i18n.current(self.settings)  # the panel's text and Claude's replies
        self.ready = False
        self.pending = []
        self.context_items = None
        self.image_reads = {}
        self.review_writes = {}  # tool id -> design-review.md (or a document) being written in this run
        self.review_mds = []  # the review and documents written in this run, shown when the run ends
        self.plan_writes = {}  # tool id -> block-plan.json being written (shown once written)
        self.card_windows = {}  # (kind, normcased path) -> CardWindow showing that plan or review
        self.activity, self.activity_sent = ("waiting", ""), 0.0
        self.thinking_tokens = 0
        self.thought, self.thought_started = "", 0.0
        self.summaries = True  # turned off if the model refuses THINKING_SUMMARIES
        self.summaries_on = False  # asked for in the current run
        self.problems = {}  # id -> error details offered for reporting
        self.share_files = []
        self.sharing = False
        self.update_loop = False
        self.unreachable_text = "Not connected to KiCad (is its API server on?)"
        self.unreachable_at = 0.0
        self.library_checked = 0.0
        self.polling = False  # a context poll is running in the background
        _live_panel = self
        install_excepthook()

        self.web = wx.html2.WebView.New(self, backend=web_backend())
        self.web.AddScriptMessageHandler("wx")
        self.web.EnableAccessToDevTools(False)
        self.web.Bind(wx.html2.EVT_WEBVIEW_SCRIPT_MESSAGE_RECEIVED, self.on_message)
        self.web.Bind(wx.html2.EVT_WEBVIEW_NAVIGATING, self.on_navigating)
        self.web.Bind(wx.html2.EVT_WEBVIEW_NEWWINDOW, self.on_new_window)
        self.load_page()

        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda evt: self.push_context())
        self.Bind(wx.EVT_SHOW, self.on_show)
        self.Bind(wx.EVT_ACTIVATE, self.capture_on_activate)
        self.Bind(wx.EVT_CLOSE, lambda evt: self.conceal())

        # The display the user just clicked the toolbar button on.
        width = 380
        index = wx.Display.GetFromPoint(wx.GetMousePosition())
        area = wx.Display(max(index, 0)).GetClientArea()
        self.SetSize(width, max(area.height - 200, 460))
        self.SetPosition((area.right - width - 30, area.top + 120))
        self.floating = self.GetRect()  # where it goes back to when it's detached
        self.dock = None
        if config.IS_WINDOWS:
            self.make_dock()

    # ---- beside KiCad's window (dock.py) -------------------------------------

    def make_dock(self):
        from . import dock, dock_win
        from .sources import EDITOR_TITLES

        width = self.settings.get("dock_width")
        self.dock = dock.Dock(self.GetHandle(), getattr(self.source, "pid", 0), EDITOR_TITLES.values(),
                              dock_win, later=lambda fn: wx.CallAfter(self.safe, fn), show=self.dock_show,
                              width=width if isinstance(width, int) else dock.WIDTH)
        dock_win.match_title_bar(self.GetHandle())
        self.dock_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda evt: self.dock.refresh(), self.dock_timer)

        def then(fn):
            def handler(evt):
                evt.Skip()
                fn(evt)
            return handler

        self.Bind(wx.EVT_MOVE_START, then(lambda evt: self.dock.drag_start()))
        self.Bind(wx.EVT_MOVE_END, then(lambda evt: self.dock_dragged()))
        self.Bind(wx.EVT_SIZE, then(lambda evt: self.dock.drag_size()))
        self.Bind(wx.EVT_ACTIVATE, then(lambda evt: evt.GetActive() and self.dock.on_activate()))

    def set_docked(self, on):
        """Put the panel beside KiCad's editor, or let it float. Docked, the pin doesn't count:
        the panel comes to the front with KiCad and goes behind other programs with it."""
        if on == self.dock.on:
            return
        self.float_on_top(not on and self.settings.get("on_top", config.IS_WINDOWS))
        if on:
            self.floating = self.GetRect()
            self.dock.start()
            self.dock_timer.Start(1000)
        else:
            self.dock_timer.Stop()
            self.dock.stop()
        self.emit("docked", value=on)

    def dock_show(self, shown):
        for window in [self] + list(self.card_windows.values()):
            window.ShowWithoutActivating() if shown else window.Hide()

    def dock_dragged(self):
        did = self.dock.drag_end()
        if did == "detach":  # the user pulled it off KiCad: it stays where it was dropped
            self.set_docked(False)
            self.settings["docked"] = False
            config.save_settings(self.settings)
        elif did == "width":
            self.settings["dock_width"] = self.dock.width
            config.save_settings(self.settings)

    def msg_dock(self, msg):
        """The header's button: beside KiCad's window, or a window that floats."""
        if not self.dock:
            return
        on = self.settings["docked"] = bool(msg.get("value"))
        config.save_settings(self.settings)
        self.set_docked(on)
        if not on:
            self.SetRect(self.floating)

    def conceal(self):
        """Hide the panel; KiCad gets its size back."""
        self.Hide()
        if self.dock and self.dock.on:
            self.set_docked(False)

    def float_on_top(self, on_top):
        style = self.GetWindowStyleFlag()
        self.SetWindowStyleFlag(style | wx.STAY_ON_TOP if on_top else style & ~wx.STAY_ON_TOP)

    # ---- page bridge -------------------------------------------------------

    def load_page(self):
        self.ready = False
        self.context_items = None
        # Messages still waiting for the old page belong to the chat being cleared.
        self.pending = [d for d in self.pending
                        if d["kind"] not in history.KINDS + ("note", "busy", "activity")]
        with open(HTML_PATH, encoding="utf-8") as f:
            self.web.SetPage(f.read(), "")

    def emit(self, kind, **data):
        data["kind"] = kind
        for window in list(self.card_windows.values()):
            window.follow(data)
        if not self.ready:
            self.pending.append(data)
            return
        self.send_to_page(data)

    def send_to_page(self, data):
        # Never the synchronous RunScript: it waits in a nested event loop, which runs the
        # next queued emit, which waits in another one... A burst of tool events nested them
        # until the panel froze at 100% CPU. The page runs async scripts in order.
        self.web.RunScriptAsync(f"app.event({json.dumps(data)})")

    def say(self, kind, **data):
        """Emit a chat message and keep it in the saved chat."""
        self.events.append(history.stored(kind, data))
        self.emit(kind, **data)

    def save_chat(self):
        if self.chat_cwd:
            history.save(self.chat_cwd, self.session_id, self.events)

    def open_chat(self, cwd):
        """Switch to the project's chat, continuing the last one if it was saved."""
        self.save_chat()
        if self.events:
            self.load_page()
        for window in list(getattr(self, "card_windows", {}).values()):
            window.Close()  # another project's plan or review
        self.chat_cwd = cwd
        # With two KiCads open, each has a panel: the title says whose this is.
        project = os.path.basename(cwd.rstrip(os.sep)) if cwd != os.path.expanduser("~") else ""
        self.SetTitle("PowerLab Assistant" + (f" — {project}" if project else ""))
        self.session_id, self.events = history.load(cwd)
        self.fresh = bool(self.events)
        for event in self.events:
            if event["kind"] == "image":
                self.show_image(event.get("path", ""), record=False)
            elif event["kind"] == "review":
                self.emit(**dict(event, **review.card(event.get("path", ""))))
            elif event["kind"] == "plan":
                self.emit(**dict(event, **plan.card(event.get("path", ""))))
            else:
                self.emit(**event)
        if self.events:
            self.emit("busy", value=False)  # tools cut off last time stop spinning
            self.emit("note", level="info", text="Your last chat on this project. To save tokens, "
                      "your next message continues it with only your last prompts and the project. "
                      "Press + for a new chat.")

    def in_background(self, work, done):
        """Run work() off the GUI thread (network, git, subprocesses), then done(result)."""
        def runner():
            try:
                result = work()
            except Exception as exc:  # report, don't lose it in a thread
                result = exc
            wx.CallAfter(self.safe, done, result)

        threading.Thread(target=runner, daemon=True).start()

    def on_message(self, evt):
        try:
            msg = json.loads(evt.GetString())
        except ValueError:
            return
        kind = msg.get("type")
        handler = getattr(self, "msg_" + str(kind), None)
        if handler:
            handler(msg)

    def msg_ready(self, msg):
        self.ready = True
        self.emit(**i18n.page_event(self.lang))  # first: the cards below are drawn in it
        for data in self.pending:
            self.send_to_page(data)
        self.pending = []
        self.emit("suggestions", items=[{"label": l, "text": t} for l, t in self.source.suggestions])
        if config.IS_MAC:
            self.emit("permissions_available")
        self.emit_models()
        self.emit("on_top", value=bool(self.settings.get("on_top", config.IS_WINDOWS)))
        if self.dock:
            self.emit("docked", value=self.dock.on)
        if self.settings.get("notice_version", 0) < config.NOTICE_VERSION:
            self.emit("notice")
        self.emit_attached()
        if self.limits:
            text, tip = usage.summary(self.limits, 0, 0)
            self.emit("usage", text=text, tip=tip)
        self.in_background(lambda: (attachments.clean_old(), attachments.clean_old(VIEWS_DIR)),
                           lambda result: None)
        self.push_context()
        self.check_library(force=True)
        self.check_updates()

    def msg_attach(self, msg):
        with wx.FileDialog(self, "Attach files for Claude", wildcard="All files (*.*)|*.*",
                           style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.attached += [p for p in dlg.GetPaths() if p not in self.attached]
        self.emit_attached()

    def msg_attach_data(self, msg):
        try:
            self.attached.append(attachments.save_data(msg.get("name", ""), msg.get("data", "")))
        except ValueError as exc:
            self.emit("note", level="warn", text=f"Couldn't attach {msg.get('name') or 'that'}: {exc}.")
        self.emit_attached()

    def msg_attach_remove(self, msg):
        index = msg.get("index")
        if isinstance(index, int) and 0 <= index < len(self.attached):
            del self.attached[index]
        self.emit_attached()

    def emit_attached(self):
        self.emit("attachments", items=[os.path.basename(p) for p in self.attached])

    def msg_notice_ok(self, msg):
        self.settings["notice_version"] = config.NOTICE_VERSION
        config.save_settings(self.settings)

    def msg_send(self, msg):
        text = msg.get("text", "").strip()
        if not text and self.attached:
            text = "Have a look at the attached files."
        self.run(text)

    def msg_stop(self, msg):
        if self.proc:
            self.proc.terminate()

    def msg_new(self, msg):
        if self.proc:
            self.proc.terminate()
        self.session_id = None
        self.events = []
        self.fresh = False
        self.save_chat()
        self.load_page()

    # ---- past conversations (sessions.py) -----------------------------------

    def msg_history(self, msg):
        """The project's past conversations, from Claude Code's own records."""
        cwd = self.chat_cwd
        self.emit("history_sheet", checking=True, items=[])
        self.in_background(lambda: sessions.list_sessions(cwd) if cwd else [],
                           lambda rows: self.emit("history_sheet", items=[] if isinstance(
                               rows, Exception) else rows, current=self.session_id or ""))

    def write_transcript(self, session_id, then):
        cwd = self.chat_cwd

        def done(path):
            if isinstance(path, FileNotFoundError):
                self.emit("note", level="warn", text="Claude Code no longer has this conversation "
                          "(it deletes them after about a month).")
                return
            if isinstance(path, Exception):
                self.problem("error", "Couldn't write the transcript.", "transcript failed",
                             type(path).__name__)
                return
            then(path)

        self.in_background(lambda: sessions.write_transcript(cwd, session_id), done)

    def msg_history_open(self, msg):
        """Write a conversation's transcript into the project's chat-history folder and open it."""
        self.write_transcript(msg.get("id", ""), open_path)

    def msg_history_continue(self, msg):
        """A new chat with the transcript attached, and a first message ready to send."""
        def then(path):
            self.msg_new({})
            self.attached = [path]
            self.emit_attached()
            self.emit("prefill", continue_from=os.path.basename(path))

        self.write_transcript(msg.get("id", ""), then)

    def msg_open(self, msg):
        if os.path.isfile(msg.get("path", "")):
            open_path(msg["path"])

    # ---- macOS permissions -------------------------------------------------

    def permission_folders(self):
        folders = []
        if self.chat_cwd and self.chat_cwd != os.path.expanduser("~"):
            folders.append(("project", self.chat_cwd))
        lib = config.library_path()
        if lib:
            folders.append(("library", lib))
        return folders

    def msg_permissions(self, msg):
        """The permissions sheet: what macOS allows KiCad (and so the panel and Claude)."""
        if not config.IS_MAC:
            return
        from . import kicad_window

        folders = self.permission_folders()
        self.emit("permissions_sheet", checking=True, items=[])
        self.in_background(lambda: kicad_window.permissions(folders),
                           lambda items: self.emit("permissions_sheet", items=[] if isinstance(
                               items, Exception) else items))

    def msg_permission_ask(self, msg):
        if not config.IS_MAC:
            return
        from . import kicad_window

        kind = str(msg.get("id", ""))
        folders = self.permission_folders()

        def work():
            kicad_window.ask_permission(kind)  # waits while macOS asks
            return kicad_window.permissions(folders)

        self.in_background(work, lambda items: self.emit("permissions_sheet", items=[] if isinstance(
            items, Exception) else items))

    def msg_permission_settings(self, msg):
        if not config.IS_MAC:
            return
        from . import kicad_window

        subprocess.Popen(["open", kicad_window.settings_url(str(msg.get("id", "")))],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def msg_locate(self, msg):
        """A `kicad:` link was clicked: show that place in the PCB editor (and, through
        KiCad's cross-probing, in the schematic editor)."""
        target = str(msg.get("target", ""))[:2000]
        locate = getattr(self.source, "locate", None)
        if not target or not locate:
            return

        def done(result):
            if isinstance(result, Exception):
                self.emit("note", level="warn", text="Couldn't show it in KiCad. Open the board in "
                          "the PCB editor (with the KiCad API on) and click again.")
                return
            count, missing = result
            if count:
                self.source.show_pcb_editor()
            if missing:
                self.emit("note", level="warn" if not count else "info",
                          text="Not found on the board: " + ", ".join(missing))

        self.in_background(lambda: locate(target), done)

    def msg_plan_move(self, msg):
        """The user dragged a block (or switched its side) on a block plan card: write it
        into the plan file and redraw the card. Their moves reach Claude when they send them."""
        path = str(msg.get("path", ""))
        if not plan.is_plan(path) or not os.path.isfile(path):
            return
        if self.chat_cwd and not os.path.normcase(os.path.abspath(path)).startswith(
                os.path.normcase(os.path.abspath(self.chat_cwd)) + os.sep):
            return  # only plans in this chat's project
        try:
            lines = plan.move(path, list(msg.get("moves") or [])[:50])
            data = plan.card(path)
        except (OSError, ValueError) as e:
            self.emit("note", level="warn", text=f"The block plan couldn't be changed: {e}")
            return
        self.emit("plan_update", **dict(data, lines=lines, undo=bool(msg.get("undo"))))

    def msg_open_card(self, msg):
        """A block plan or review in a window of its own (one per file), bigger than its tab
        in the panel."""
        kind, path = msg.get("card"), str(msg.get("path", ""))
        check = {"plan": plan.is_plan, "review": review.is_review}.get(kind)
        if not check or not check(path) or not os.path.isfile(path):
            self.emit("note", level="warn", text="That file is no longer there.")
            return
        if self.chat_cwd and not os.path.normcase(os.path.abspath(path)).startswith(
                os.path.normcase(os.path.abspath(self.chat_cwd)) + os.sep):
            return  # only this chat's project
        key = (kind, os.path.normcase(path))
        window = self.card_windows.get(key)
        if not window:
            window = self.card_windows[key] = CardWindow(self, kind, path)
        window.Show()
        window.Raise()

    def msg_reload(self, msg):
        self.reload_editor()

    def emit_models(self):
        self.emit("models", current=self.model, effort=self.effort,
                  items=model_items(self.settings.get("resolved")))

    def msg_model(self, msg):
        if msg.get("id") in [m[0] for m in MODELS]:
            self.settings["model"] = msg["id"]
            config.save_settings(self.settings)
            self.emit("model", current=self.model, effort=self.effort)

    def msg_effort(self, msg):
        """Effort for the current model, from the next message on (even mid-chat)."""
        if msg.get("level") in model_efforts(models.resolve(self.model, self.settings.get("resolved")) or self.model):
            self.settings.setdefault("efforts", {})[self.model] = msg["level"]
            config.save_settings(self.settings)
        self.emit("model", current=self.model, effort=self.effort)

    def msg_on_top(self, msg):
        """The pin in the header: keep the panel above other windows, or not."""
        on_top = bool(msg.get("value"))
        self.float_on_top(on_top)
        self.settings["on_top"] = on_top
        config.save_settings(self.settings)
        self.emit("on_top", value=bool(self.GetWindowStyleFlag() & wx.STAY_ON_TOP))

    def msg_language(self, msg):
        if msg.get("code") in i18n.CODES:
            self.lang = self.settings["language"] = msg["code"]
            config.save_settings(self.settings)
            self.emit(**i18n.page_event(self.lang))
            for window in list(self.card_windows.values()):
                window.send(i18n.page_event(self.lang))

    def msg_save_send(self, msg):
        if self.held_text:
            self.save_then_send()

    def msg_terminal(self, msg):
        snap = self.snapshot()
        cwd = snap.cwd if snap else os.path.expanduser("~")
        open_terminal(self.claude, cwd, snap.context if snap else "", self.session_id, self.api_env())

    def on_navigating(self, evt):
        url = evt.GetURL()
        if url.startswith(("http://", "https://")):
            evt.Veto()
            wx.LaunchDefaultBrowser(url)

    def on_new_window(self, evt):
        wx.LaunchDefaultBrowser(evt.GetURL())

    def on_show(self, evt):
        if evt.IsShown():
            self.push_context()
            self.timer.Start(1000)
            self.check_library()
            if self.ready:
                self.check_updates()  # cached: asks GitHub only if the last check is over CHECK_EVERY old
        else:
            self.timer.Stop()
        evt.Skip()

    def snapshot(self):
        """What KiCad has open, or None. The error is kept: it isn't always KiCad's (#128)."""
        try:
            snap = self.source.snapshot()
        except Exception as exc:  # e.g. KiCad's API server is off or KiCad closed
            self.snapshot_error = exc
            return None
        self.snapshot_error = None
        return snap

    def push_context(self):
        """Show what KiCad has open and selected (every second while the panel is shown)."""
        if not POLL_IN_BACKGROUND:
            self.apply_context(*self.gather_context())
            return
        # Asking KiCad and reading its windows can take a while (KiCad busy filling zones,
        # the first look at its language): never on the GUI thread, never two at once.
        if self.polling:
            return
        self.polling = True

        def done(result):
            self.polling = False
            if not isinstance(result, Exception):
                self.apply_context(*result)

        self.in_background(self.gather_context, done)

    def gather_context(self):
        snap = self.snapshot()
        status_text = None
        if not snap:
            # Say why, refreshed at most every 15 s (it lists running processes).
            status = getattr(self.source, "unreachable_status", None)
            if status and time.time() - self.unreachable_at > 15:
                self.unreachable_at = time.time()
                status_text = status()
        return snap, status_text

    def apply_context(self, snap, status_text=None):
        if status_text is not None:
            self.unreachable_text = status_text
        items = snap.chips if snap else [self.unreachable_text]
        if snap and snap.cwd != self.chat_cwd and not self.proc and not self.sending:
            self.open_chat(snap.cwd)
        if items != self.context_items and self.ready:
            self.context_items = items
            self.emit("context", items=items)

    def safe(self, fn, *args, **kwargs):
        if self:  # panel may have been destroyed with KiCad
            fn(*args, **kwargs)

    # ---- problems and reports ---------------------------------------------

    def problem(self, level, text, kind, detail=""):
        """Show a problem with a Report button. Nothing is sent unless the user submits."""
        pid = str(len(self.problems) + 1)
        self.problems[pid] = {"kind": kind, "detail": detail}
        report.note_event("problem", kind)
        self.emit("note", level=level, text=text,
                  action={"label": "Report", "type": "report", "id": pid})

    def msg_report(self, msg):
        error = self.problems.get(msg.get("id", ""))
        editor, model = self.source.editor, self.model
        kicad = self.source.kicad_version() if hasattr(self.source, "kicad_version") else ""
        title = f"[{editor}] " + (error["kind"] if error else "Problem report")
        processes = getattr(self.source, "process_summary", None)

        def work():
            extra = [f"kicad_processes: {processes()}"] if processes else []
            return report.diagnostics(editor, model, kicad, error, extra), report.gh_ready()

        def done(result):
            if isinstance(result, Exception):
                result = (report.diagnostics(editor, model, kicad, error), False)
            diag, gh = result
            self.emit("report_sheet", title=title, diagnostics=diag, gh=gh)

        self.in_background(work, done)

    def msg_report_submit(self, msg):
        title = msg.get("title", "").strip() or "Problem report"
        what = msg.get("what", "")
        diag = msg.get("diagnostics", "")
        if msg.get("via") == "gh":
            def done(result):
                ok, info = result if not isinstance(result, Exception) else (False, str(result))
                if ok:
                    self.emit("note", level="info", text=f"Report filed: {info} Thank you!")
                else:
                    self.emit("note", level="warn", text="Couldn't file it with GitHub; opening the form instead.")
                    wx.LaunchDefaultBrowser(report.prefilled_url(title, what, diag))

            self.in_background(lambda: report.submit_with_gh(title, what, diag), done)
        else:
            wx.LaunchDefaultBrowser(report.prefilled_url(title, what, diag))
            self.emit("note", level="info", text="The report form is open in your browser. "
                                                 "Check it and press Submit there.")

    def msg_gh_connect(self, msg):
        """Connect GitHub (the user's own account) with GitHub's CLI, in a visible console."""
        gh = find_gh()
        if gh:
            open_console([gh, "auth", "login", "--hostname", "github.com", "--web"])
        elif config.IS_LINUX:
            self.emit("note", level="info", text="Install the GitHub CLI (gh) with your system's package "
                                                 "manager (see https://cli.github.com), then press Check again.")
            return
        elif not config.IS_WINDOWS:
            script = ("echo 'Installing GitHub CLI (Homebrew)...'; "
                      "if ! command -v brew >/dev/null; then echo 'Homebrew is needed: https://brew.sh'; "
                      "else brew install gh && gh auth login --hostname github.com --web; fi; "
                      "echo 'Done. You can close this window.'")
            open_console(["/bin/bash", "-lc", script])
        else:
            script = ("Write-Host 'Installing GitHub CLI (winget)...'; "
                      "winget install --id GitHub.cli -e --source winget; "
                      "& \"$env:ProgramFiles\\GitHub CLI\\gh.exe\" auth login --hostname github.com --web; "
                      "Write-Host 'Done. You can close this window.'")
            open_console(["powershell", "-NoProfile", "-NoExit", "-Command", script])
        self.emit("note", level="info", text="Finish signing in to GitHub in the console window, "
                                             "then press Check again.")

    def msg_gh_check(self, msg):
        self.in_background(report.gh_ready, lambda ok: self.emit("gh_status", ok=ok is True))

    # ---- plugin updates -------------------------------------------------------

    def check_updates(self):
        """Ask GitHub (anonymously, at most every CHECK_EVERY) whether a newer stable
        version exists. Also re-checks that often while the panel stays open."""
        if not self.update_loop:
            self.update_loop = True

            def periodic():
                self.check_updates()
                wx.CallLater(updates.CHECK_EVERY * 1000, self.safe, periodic)

            wx.CallLater(updates.CHECK_EVERY * 1000, self.safe, periodic)

        def done(result):
            if isinstance(result, Exception):
                return  # offline or GitHub unreachable: try again next time
            config.save_settings(self.settings)
            if result["available"]:
                result["self_update"] = updates.can_self_update()
                self.emit("update", **result)

        self.in_background(lambda: updates.check(self.settings), done)

    def msg_plugin_update(self, msg):
        report.note_event("plugin update")
        if updates.start_update():
            self.emit("note", level="info", text="Updating in the console window. Restart KiCad when it says done.")
        else:
            wx.LaunchDefaultBrowser(msg.get("url") or updates.RELEASES_URL)
            self.emit("note", level="info", text="This copy wasn't installed from a git clone, so the release "
                                                 "page is open in your browser: download it and run install.ps1 -Update.")

    def msg_whats_new(self, msg):
        wx.LaunchDefaultBrowser(msg.get("url") or updates.RELEASES_URL)

    # ---- library sync and sharing -------------------------------------------

    def check_library(self, force=False):
        if not config.library_path():
            self.emit("library", configured=False)
            return
        if not force and time.time() - self.library_checked < LIBRARY_CHECK_EVERY:
            return
        self.library_checked = time.time()

        def done(result):
            if isinstance(result, Exception):
                return
            data = result.as_dict()
            data["vars_ok"] = library.path_variables_ok()
            self.emit("library", configured=True, **data)

        self.in_background(library.status, done)

    def msg_lib_update(self, msg):
        aside = msg.get("id") == "aside"  # the blocked note's button: back up the edits first
        report.note_event("library update", "set aside" if aside else "")

        def work():
            backup = library.set_aside() if aside else ""
            return library.update() + (backup,)

        def done(result):
            ok, info, backup = result if not isinstance(result, Exception) else (False, str(result), "")
            if backup:
                self.emit("note", level="info", text=f"Your edited library files are kept in {backup}.")
            if not ok and isinstance(info, dict):  # issue #87: not everyone can share them
                files = info["blocked"]
                names = ", ".join(os.path.basename(f) for f in files[:3]) + (" …" if len(files) > 3 else "")
                self.emit("note", level="warn",
                          text=f"The library update changes files you've edited here ({names}). "
                               "Share your edits first, or set them aside: they're copied to a backup "
                               "folder next to the library and the update goes ahead.",
                          action={"label": "Set aside and update", "type": "lib_update", "id": "aside"})
            elif ok and info:
                self.emit("note", level="info", text="Library updated. New libraries: "
                          + ", ".join(info[:8]) + (" …" if len(info) > 8 else "")
                          + ". Restart KiCad to see them.")
            elif ok:
                self.emit("note", level="info", text="Library updated. If a changed part doesn't "
                                                     "look updated yet, restart KiCad.")
            else:
                self.problem("warn", info, "library update failed")
            self.check_library(force=True)

        self.in_background(work, done)

    def msg_lib_share(self, msg):
        if self.sharing:
            self.emit("note", level="info", text="A pull request is already being opened; wait for it to finish.")
            return
        path = config.library_path()

        def work():
            files = library.changed_files(path)
            return {"files": files, "check": library.run_checker(path, files) if files else None,
                    "login": library.gh_login()}

        def done(result):
            if isinstance(result, Exception):
                self.problem("error", "Couldn't prepare the library changes.", "library share prepare",
                             report.plugin_traceback(type(result), result, result.__traceback__))
                return
            self.share_files = result["files"]
            self.emit("share_sheet", **result)

        self.in_background(work, done)

    def msg_share_submit(self, msg):
        chosen = set(msg.get("paths", []))
        files = library.with_datasheet_lists([f for f in self.share_files if f["path"] in chosen],
                                             self.share_files)
        login = msg.get("login", "")
        if not files or not login or self.sharing:
            return  # nothing chosen, or a share is already running (pressing twice made duplicate PRs)
        self.sharing = True
        title = msg.get("title", "").strip() or "Add library parts"
        report.note_event("library share", f"{len(files)} files")
        self.emit("note", level="info", text="Opening the pull request… (forking and uploading can take a minute)")

        def done(result):
            self.sharing = False
            ok, info = result if not isinstance(result, Exception) else (False, str(result))
            if ok:
                self.emit("note", level="info", text=f"Pull request opened: {info}. It merges automatically "
                                                     "once the library checks pass (lab members), then "
                                                     "everyone gets it with Update.")
            else:
                self.problem("warn", info, "library share failed")
            self.check_library(force=True)

        self.in_background(lambda: library.contribute(title, msg.get("description", ""), files, login), done)

    # ---- running claude ----------------------------------------------------

    @property
    def model(self):
        """The picker's alias ("opus"); a full id saved before aliases counts as its family."""
        return models.alias_of(self.settings.get("model", DEFAULT_MODEL))

    @property
    def effort(self):
        """The effort chosen for the current model ("" if it takes none). Each model keeps its
        own; a model never chosen for starts from the old single setting, else high."""
        levels = model_efforts(models.resolve(self.model, self.settings.get("resolved")) or self.model)
        if not levels:
            return ""
        effort = self.settings.get("efforts", {}).get(self.model) or self.settings.get("effort", DEFAULT_EFFORT)
        return effort if effort in levels else DEFAULT_EFFORT

    def api_env(self):
        """Point Claude's kicad tools at this panel's KiCad (another may be open)."""
        api_env = getattr(self.source, "api_env", None)
        return api_env() if api_env else {}

    def has_unsaved(self):
        check = getattr(self.source, "unsaved", None)
        return bool(check and check())

    def save_then_send(self):
        text, self.held_text = self.held_text, ""
        if not self.source.save():
            self.problem("error", "Couldn't save from here. Press Ctrl+S in KiCad, then send again.",
                         "save via menu failed")
            return
        deadline = time.time() + 8

        def wait():
            if not self.has_unsaved():
                self.run(text)
            elif time.time() < deadline:
                wx.CallLater(200, self.safe, wait)
            else:
                self.problem("error", "KiCad didn't finish saving. Save it there, then send again.",
                             "save timed out")

        wx.CallLater(200, self.safe, wait)

    def reload_editor(self):
        def done(ok):
            report.note_event("reload", "ok" if ok else "failed")
            if ok:
                self.emit("note", level="info", text="Reloaded the schematic in KiCad.")
            else:
                self.problem("warn", "Couldn't reload automatically. Use File → Revert in KiCad.",
                             "automatic reload failed")

        self.source.reload(lambda ok: self.safe(done, ok))

    def run(self, text):
        if not text or self.proc or self.sending:
            return
        if self.has_unsaved():
            # Claude edits the files on disk; unsaved editor changes would be stale for
            # Claude and lost when the panel reloads the editor afterwards.
            self.held_text = text
            self.emit("note", level="warn",
                      text="The schematic has unsaved changes. Save first so Claude works on the "
                           "latest version and the reload afterwards doesn't lose anything.",
                      action={"label": "Save & send", "type": "save_send"})
            return
        capture = getattr(self.source, "capture_selection", None)
        if capture:  # schematic: read the live selection right before sending
            self.sending = True  # blocks a second send while the selection is read
            capture(self.GetHandle(), lambda: self.safe(self.launch, text))
        else:
            self.launch(text)

    def capture_on_activate(self, evt):
        evt.Skip()
        capture = getattr(self.source, "capture_selection", None)
        if evt.GetActive() and capture and not self.proc and not self.sending and not self.capturing:
            self.capturing = True

            def done():
                self.capturing = False
                self.push_context()

            capture(self.GetHandle(), lambda: self.safe(done))

    def kicad_snapshot(self):
        """The snapshot for a send. Asks KiCad itself, even if a background poll found it
        down a moment ago (#124)."""
        retry = getattr(self.source, "retry_now", None)
        if retry:
            retry()
        return self.snapshot()

    def wait_for_kicad(self, text, files):
        """KiCad didn't answer the send (#124). Ask again for up to KICAD_WAIT seconds, then
        start Claude, or say why KiCad can't be reached. Further sends wait meanwhile."""
        self.sending = True
        deadline = time.time() + KICAD_WAIT
        self.emit("note", level="info", text="KiCad isn't answering right now. Sending as soon as it does…")

        def again():
            snap = self.kicad_snapshot()
            if snap is not None:
                self.launch(text, files, snap)
            elif time.time() < deadline:
                wx.CallLater(KICAD_WAIT_STEP_MS, self.safe, again)
            else:
                self.sending = False
                self.kicad_wait_failed()

        wx.CallLater(KICAD_WAIT_STEP_MS, self.safe, again)

    def kicad_wait_failed(self):
        """The send gave up on KiCad. If KiCad answers a ping now, the snapshot failed on the
        panel's own error (reading the windows, say), not on KiCad: say so, and put where it
        failed into the report instead of "KiCad is busy" (#128). The exception's text stays
        out: it may quote the project's paths."""
        err = getattr(self, "snapshot_error", None)
        detail = report.plugin_traceback(type(err), err, err.__traceback__, message=False) if err else ""
        alive = getattr(self.source, "alive", None)
        if err is not None and alive and alive():
            self.problem("error", "KiCad is answering, but the panel failed while reading what it "
                         "has open. Please send a report with the button: it says where the panel "
                         "failed, without your project's names.", "kicad snapshot failed", detail)
            return
        reason = getattr(self.source, "unreachable_reason", None)
        self.problem("error", reason() if reason else (
            "Can't reach KiCad. Turn on Preferences → Plugins → Enable KiCad API, "
            "then reopen the panel."), "kicad not reachable", detail)

    def launch(self, text, files=None, snap=None):
        """Start Claude on a message. files is given only when resending (see finished); snap
        when wait_for_kicad already has KiCad's answer."""
        if snap is None:
            snap = self.kicad_snapshot()
        if snap is None:
            self.wait_for_kicad(text, files)
            return
        self.sending = False
        self.stale_session = False
        if snap.cwd != self.chat_cwd:
            self.open_chat(snap.cwd)
        resend = files is not None
        fresh, earlier = "", ""
        if self.fresh and self.events:
            before = self.events
            if resend:  # the message is already in the chat: it isn't one of the last prompts
                users = [i for i, e in enumerate(before) if e["kind"] == "user"]
                before = before[:users[-1]] if users else before
            earlier = history.write_earlier(snap.cwd, before)
            fresh = continue_note(before, earlier, snap.cwd)
        args = [
            self.claude, "-p",
            "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--append-system-prompt",
            snap.context + "\n" + PANEL_NOTE + views_note() + i18n.reply_note(self.lang),
        ]
        if not resend:
            files, self.attached = self.attached, []
        extra = attachments.folders(files) + [VIEWS_DIR] + ([os.path.dirname(earlier)] if earlier else [])
        extra += [d for d in [config.datasheet_dir()] if d]  # read_datasheet's renders, for Read
        for d in config.work_dirs() + [f for f in extra if f not in config.work_dirs()]:
            args += ["--add-dir", d]
        if self.session_id and not fresh:
            args += ["--resume", self.session_id]
        self.fresh = False
        if self.model:
            args += ["--model", self.model]
        if self.effort:  # read at every message: a change applies to the next one
            args += ["--effort", self.effort]
        args += ["--allowedTools", ",".join(ALLOWED_TOOLS)]
        args += ["--disallowedTools", ",".join(DISALLOWED_TOOLS + install_denies())]

        if not resend:
            self.say("user", text=text, files=[os.path.basename(p) for p in files])
            self.emit_attached()
            self.save_chat()
        self.retry = (text, files) if self.session_id and not fresh else None
        report.note_event("send", self.source.editor)
        self.watched = {p: os.path.getmtime(p) for p in snap.watch if os.path.isfile(p)}
        self.kicad_tools = {}
        self.started = time.time()
        self.last_text = ""
        self.got_result = False
        self.signed_out = False
        self.activity, self.activity_sent = ("waiting", ""), time.time()
        self.thinking_tokens = 0
        self.thought = ""
        env = clean_env()
        env.update(self.api_env())
        # The user's claude.ai connectors (#97): Claude Code loads them into every session, but
        # their tools aren't in ALLOWED_TOOLS and a headless run can't ask, so a call to one only
        # failed with a permission error. The terminal session (open_terminal) keeps them.
        env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
        self.summaries_on = (self.summaries and self.model in SUMMARY_MODELS
                             and "CLAUDE_CODE_EXTRA_BODY" not in env)
        if self.summaries_on:
            env["CLAUDE_CODE_EXTRA_BODY"] = THINKING_SUMMARIES
        try:
            self.proc = subprocess.Popen(
                args, cwd=snap.cwd, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace",
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError as exc:
            self.attached = files + self.attached
            self.emit_attached()
            self.problem("error", f"Could not start Claude Code: {exc}", "claude failed to start",
                         type(exc).__name__)
            return
        self.proc.stdin.write(f"{text}{attachments.prompt_suffix(files)}{fresh}\n\n<kicad_state>\n{snap.state}\n</kicad_state>")
        self.proc.stdin.close()
        self.emit("busy", value=True)
        threading.Thread(target=self.read_stream, args=(self.proc,), daemon=True).start()

    def read_stream(self, proc):
        for line in proc.stdout:
            line = line.strip()
            if not line or line.startswith("No conversation found"):
                continue  # an expired session; handled with the result
            try:
                msg = json.loads(line)
            except ValueError:
                if sign_in_note(line):
                    wx.CallAfter(self.safe, self.ask_sign_in, line)
                else:
                    wx.CallAfter(self.safe, self.emit, "note", level="info", text=line)
                continue
            wx.CallAfter(self.safe, self.handle, msg)
        proc.wait()
        wx.CallAfter(self.safe, self.finished, proc.returncode)

    def handle(self, msg):
        kind = msg.get("type")
        if kind == "system" and msg.get("subtype") == "init":
            self.session_id = msg.get("session_id")
            self.save_chat()
            ran = msg.get("model") or ""
            if self.model in models.ALIASES and models.alias_of(ran) == self.model \
                    and self.settings.get("resolved", {}).get(self.model) != ran:
                self.settings.setdefault("resolved", {})[self.model] = ran  # a new release
                config.save_settings(self.settings)
                self.emit_models()
        elif kind == "system" and msg.get("subtype") == "api_retry":
            self.set_activity("retry")
        elif kind == "system" and msg.get("subtype") == "thinking_tokens":
            self.thinking_tokens = msg.get("estimated_tokens") or self.thinking_tokens
            self.set_activity("thinking")
        elif kind == "stream_event":
            event = msg.get("event") or {}
            block = event.get("content_block") or {}
            if event.get("type") == "content_block_start" and block.get("type") in STREAM_ACTIVITY:
                name = describe_tool(block.get("name", ""), {})[0] if block.get("type") == "tool_use" else ""
                self.thinking_tokens = 0
                if block["type"] == "thinking":
                    self.thought, self.thought_started = "", time.time()
                self.set_activity(STREAM_ACTIVITY[block["type"]], name)
            else:
                delta = event.get("delta") or {}
                if delta.get("type") == "thinking_delta":
                    self.thought += delta.get("thinking") or ""
                self.set_activity(*self.activity)  # still streaming
        elif kind == "rate_limit_event":
            self.limits = usage.limits(msg) or self.limits
            text, tip = usage.summary(self.limits, 0, 0)
            self.emit("usage", text=text, tip=tip)
        elif kind == "assistant":
            for block in msg.get("message", {}).get("content", []):
                text = strip_state(block.get("text", "")) if block.get("type") == "text" else ""
                text, choices = split_choices(text)
                if text or choices:
                    self.last_text = text
                    self.say("text", text=text, **({"choices": choices} if choices else {}))
                elif block.get("type") == "thinking" and block.get("thinking", "").strip():
                    secs = time.time() - self.thought_started if self.thought_started else 0
                    self.say("thought", text=strip_state(block["thinking"]), secs=round(secs))
                    self.thought, self.thought_started = "", 0.0
                elif block.get("type") == "tool_use":
                    args = block.get("input") or {}
                    name, detail = describe_tool(block.get("name", ""), args)
                    self.say("tool", id=block.get("id"), name=name, detail=detail)
                    self.set_activity("tool", name)
                    if block.get("name", "").startswith("mcp__kicad__"):
                        self.kicad_tools[block.get("id")] = block["name"]
                    self.image_reads[block.get("id")] = (
                        tool_kind(block.get("name", "")),
                        args.get("file_path", "") if block.get("name") == "Read" else "")
                    if block.get("name") in ("Write", "Edit") and review.is_review(args.get("file_path")):
                        self.review_writes[block.get("id")] = args["file_path"]
                    if block.get("name") in ("Write", "Edit") and plan.is_plan(args.get("file_path")):
                        self.plan_writes[block.get("id")] = args["file_path"]
        elif kind == "user":
            content = msg.get("message", {}).get("content", [])
            for block in content if isinstance(content, list) else []:
                if block.get("type") != "tool_result":
                    continue
                detail = ""
                failed = bool(block.get("is_error"))
                if failed:
                    detail = block.get("content")
                    if isinstance(detail, list):
                        detail = " ".join(b.get("text", "") for b in detail if isinstance(b, dict))
                    detail = str(detail)[:200]
                name, image = self.image_reads.pop(block.get("tool_use_id"), ("tool", ""))
                tool = self.kicad_tools.pop(block.get("tool_use_id"), "")
                if tool and not failed and kicad_has_board_file(tool, block.get("content")):
                    self.board_synced()
                slip = failed and (name in OWN_TOOLS or bool(REFUSED.search(detail)))
                self.say("tool_done", id=block.get("tool_use_id"), error=failed and not slip,
                         **({"slip": True} if slip else {}), text=detail)
                written = self.review_writes.pop(block.get("tool_use_id"), None)
                if written and not failed and written not in self.review_mds:
                    self.review_mds.append(written)
                plan_path = self.plan_writes.pop(block.get("tool_use_id"), None)
                if plan_path and not failed:
                    self.show_plan(plan_path)
                report.note_event("tool", f"{name} {'slip' if slip else 'error' if failed else 'ok'}")
                if image and not failed and os.path.splitext(image)[1].lower() in IMAGE_TYPES:
                    self.show_image(image)
                if not self.image_reads:  # every tool of this step is done
                    self.set_activity("waiting")
        elif kind == "result":
            self.got_result = True
            if msg.get("is_error") and any("No conversation found" in str(e) for e in msg.get("errors") or []):
                self.stale_session = True  # Claude Code deleted the saved session; resent in finished
                return
            result = str(msg.get("result") or msg.get("subtype"))
            report.note_event("result", f"{msg.get('subtype', '')} error={bool(msg.get('is_error'))}")
            if sign_in_note(result):
                self.ask_sign_in(result)
            elif msg.get("is_error") and self.summaries_on and "thinking" in result.lower():
                self.summaries = False  # until the panel restarts
                self.emit("note", level="warn", text="This model can't show its thinking live, so the "
                          "panel stopped asking for it. Send your message again.")
            elif msg.get("is_error") and result.strip() != self.last_text:
                # Claude's own error text can mention the project, so it isn't put in reports.
                self.emit("note", level="error", text=result,
                          action={"label": "Report", "type": "report", "id": self._remember(
                              f"claude result {msg.get('subtype', 'error')}")})
            turns = msg.get("num_turns") or 0
            secs = time.time() - self.started
            main, helpers = usage.models(msg, self.model)
            helpers = [models.pretty(m) for m in helpers]
            tokens, window = usage.context(msg)
            self.say("meta", text=f"{secs:.0f}s" + (f" · {turns} steps" if turns > 1 else "")
                      + (f" · {models.pretty(main)}" + (f" · {self.effort} effort" if self.effort else "") if main else "")
                      + (f" · Claude Code's helper: {', '.join(helpers)}" if helpers else ""))
            text, tip = usage.summary(self.limits, tokens, window)
            self.emit("usage", text=text, tip=tip)
            if tokens > FRESH_AFTER_TOKENS and not msg.get("is_error"):
                self.fresh = True
                self.emit("note", level="info", text="This chat got long. To save tokens, your next "
                          "message continues it with only your last prompts and the project.")

    def board_synced(self):
        """KiCad wrote or reloaded the board file itself: its changes so far aren't a reason to
        ask the user for File → Revert (BOARD_CHANGED), only later ones are."""
        for path in self.watched:
            if path.endswith(".kicad_pcb") and os.path.isfile(path):
                self.watched[path] = os.path.getmtime(path)

    def ask_sign_in(self, text):
        """Claude Code isn't signed in, or its sign-in expired: once per message, offer the
        terminal, where /login signs in again (the panel's runs can't open a browser)."""
        if not self.signed_out:
            self.signed_out = True
            self.emit("note", level="warn", text=sign_in_note(text),
                      action={"label": "Sign in", "type": "terminal"})

    def set_activity(self, phase, name=""):
        """Tell the page what Claude is doing: on a change, and every ALIVE_EVERY seconds
        while it streams (not on every chunk, which would flood the page)."""
        now = time.time()
        if (phase, name) != self.activity or now - self.activity_sent >= ALIVE_EVERY:
            self.activity, self.activity_sent = (phase, name), now
            extra = {}
            if phase == "thinking" and self.thinking_tokens:
                extra["tokens"] = self.thinking_tokens
            if phase == "thinking" and self.thought.strip():
                extra["thought"] = self.thought[-LIVE_THOUGHT_CHARS:]
            self.emit("activity", phase=phase, name=name, **extra)

    def _remember(self, kind, detail=""):
        pid = str(len(self.problems) + 1)
        self.problems[pid] = {"kind": kind, "detail": detail}
        return pid

    def show_image(self, path, record=True):
        try:
            if os.path.getsize(path) > MAX_IMAGE_BYTES:
                return
            with open(path, "rb") as f:
                data = base64.b64encode(f.read()).decode("ascii")
        except OSError:
            return
        mime = IMAGE_TYPES[os.path.splitext(path)[1].lower()]
        (self.say if record else self.emit)("image", src=f"data:{mime};base64,{data}",
                                            name=os.path.basename(path), path=path)

    def show_plan(self, path):
        """The block plan (powerlab-placement), as soon as Claude has written it."""
        if not os.path.isabs(path) and self.chat_cwd:
            path = os.path.join(self.chat_cwd, path)
        try:
            data = plan.card(path)
        except Exception as e:  # a bad plan never breaks the chat
            self.problem("error", "The block plan couldn't be shown.", "plan failed", type(e).__name__)
            return
        self.say("plan", **data)

    def show_review(self, md_path):
        """The final design review (powerlab-design-review) in the chat, and as a PDF."""
        if not os.path.isabs(md_path) and self.chat_cwd:
            md_path = os.path.join(self.chat_cwd, md_path)

        def done(data):
            if isinstance(data, Exception):
                self.problem("error", "The design review couldn't be shown.", "review failed",
                             type(data).__name__)
                return
            self.say("review", **data)
            self.save_chat()

        self.in_background(lambda: review.build(md_path), done)

    def finished(self, returncode):
        self.proc = None
        if self.stale_session and self.retry:
            text, files = self.retry
            self.session_id = None
            self.fresh = True
            self.emit("note", level="info", text="Claude Code no longer has the earlier conversation "
                      "(it deletes old chats), so this continues it from your last prompts.")
            self.launch(text, files)
            if self.proc:
                return
        self.emit("busy", value=False)
        self.save_chat()
        for md_path in self.review_mds:
            self.show_review(md_path)
        self.review_mds = []
        if not self.got_result and returncode not in (0, None, 1, 15, -15):
            self.problem("error", f"Claude Code stopped unexpectedly (exit code {returncode}).",
                         "claude exited without a result", f"exit code {returncode}")
        changed = [p for p, t in self.watched.items() if os.path.isfile(p) and os.path.getmtime(p) != t]
        if any(p.endswith(".kicad_pcb") for p in changed):
            self.emit("note", level="warn", text=BOARD_CHANGED)
        if not any(p.endswith(".kicad_sch") for p in changed):
            return
        if not self.source.schematic_open():
            reason = getattr(self.source, "window_access", lambda: "")()
            if reason and config.IS_LINUX:
                self.emit("note", level="warn",
                          text="Claude changed the schematic. Use File → Revert in KiCad to see it. "
                               "The panel can't reload it for you: the desktop's accessibility "
                               "service or its Python bindings are missing (see the README).")
            elif reason:
                # macOS without the Accessibility permission: the editor can't be found, so it
                # may well be open, with Claude's change not in it.
                self.emit("note", level="warn",
                          text="Claude changed the schematic. Use File → Revert in KiCad to see it. "
                               "To let the panel reload it for you, turn on KiCad in System Settings "
                               "→ Privacy & Security → Accessibility.")
            return
        if not self.has_unsaved():
            self.reload_editor()  # nothing in the editor to lose: show Claude's change live
            return
        self.emit("note", level="warn", text=SCHEMATIC_CHANGED,
                  action={"label": "Reload (drops unsaved edits)", "type": "reload"})
