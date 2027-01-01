"""The panel's chat, kept per project so it survives closing the panel, the editor or KiCad.

One panel serves both editors, so each project folder has one chat: Claude Code's session
id, so the next message continues the same conversation (`--resume`), and the messages shown
in the panel, so they can be shown again. A chat reopened later isn't resumed: resuming sends
the whole conversation again, every tool result and render, with each message. It continues
in a new session told the user's prompts and Claude's last reply, with the chat so far in a
file (write_earlier) that Claude reads only if it needs to. Stored in %APPDATA%\\PowerLabKiCadAssistant\\chats.
Nothing here is ever sent anywhere or put in problem reports.
"""

import hashlib
import json
import os

from . import config

FOLDER = os.path.join(config.CONFIG_DIR, "chats")
KINDS = ("user", "text", "thought", "tool", "tool_done", "meta", "image", "review", "plan")  # panel events that make up a chat
MAX_EVENTS = 600  # older messages are dropped from the panel (Claude still has them)
MAX_OLD_PROMPTS = 50  # of those, the user's own are kept: they say what the work is for
# What a chat continued in a new session is told. Little next to the 50-60k tokens every session
# starts with, and a cut prompt loses the task: a start message's list of files to deliver, past
# the 1500 characters there used to be room for, was forgotten halfway through the job.
PROMPTS_CHARS = 12_000
REPLY_CHARS = 4_000
EDITORS = ("pcb", "schematic")  # before 0.6 each editor had its own panel and chat file


def _key(cwd):
    return hashlib.sha256(os.path.normcase(os.path.abspath(cwd)).encode("utf-8")).hexdigest()[:16]


def chat_path(cwd, folder=None):
    return os.path.join(folder or FOLDER, f"chat-{_key(cwd)}.json")


def _old_paths(cwd, folder=None):
    return [os.path.join(folder or FOLDER, f"{editor}-{_key(cwd)}.json") for editor in EDITORS]


def stored(kind, data):
    """The part of a panel event worth keeping (images, reviews and plans by path, not their data)."""
    event = {k: v for k, v in data.items() if k not in ("src", "body", "svg", "blocks", "notes", "links")}
    event["kind"] = kind
    return event


def load(cwd, folder=None):
    """(session_id or None, events) of the last chat for this project, empty if none."""
    path = chat_path(cwd, folder)
    found = []
    for p in [path] if os.path.exists(path) else _old_paths(cwd, folder):
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            found.append((data, os.path.getmtime(p)))
    if not found:
        return None, []
    # Of the two old per-editor chats, keep the longer one: the real work, not a quick "hi".
    data = max(found, key=lambda d: (len(d[0].get("events") or []), d[1]))[0]
    events = [e for e in data.get("events") or [] if isinstance(e, dict) and e.get("kind") in KINDS]
    return data.get("session_id") or None, events


def shorten(text, limit):
    """text, or its start and end around a mark saying how much is missing."""
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    tail = limit - head
    return f"{text[:head]}\n[… {len(text) - limit} characters left out …]\n{text[-tail:]}"


def prompts(events):
    """All the user's messages. An answer to a question of Claude's comes with the question:
    the button for a single question sends only the answer ("Yes")."""
    out, asked = [], []
    for e in events:
        text = (e.get("text") or "").strip()
        if e.get("kind") == "text":
            asked = e.get("choices") or []
        elif e.get("kind") == "user" and text:
            if len(asked) == 1:
                text = f"{text}\n(after the question: {asked[0].get('question', '')})"
            out.append(text)
            asked = []
    return out


def carried_prompts(events, limit=PROMPTS_CHARS):
    """(first, skipped, last) for a chat continued in a new session: the newest messages whole,
    as many as fit in limit; the chat's first one when it isn't among them, else ""; and how
    many between them were left out. Only a message too long by itself is shortened."""
    every, last, size = prompts(events), [], 0
    for text in reversed(every):
        if last and size + len(text) > limit:
            break
        last.insert(0, shorten(text, limit))
        size += len(text)
    left = len(every) - len(last)
    return (shorten(every[0], limit // 2) if left else ""), max(0, left - 1), last


def last_reply(events, limit=REPLY_CHARS):
    """What Claude said last, with the questions it asked: where the work stands."""
    for e in reversed(events):
        if e.get("kind") == "text" and ((e.get("text") or "").strip() or e.get("choices")):
            text = (e.get("text") or "").strip()
            for q in e.get("choices") or []:
                text += f"\n{q.get('question', '')} ({' / '.join(q.get('options') or [])})"
            return shorten(text.strip(), limit)
    return ""


def earlier_path(cwd, folder=None):
    return os.path.join(folder or FOLDER, "earlier", _key(cwd), "earlier-chat.md")


def write_earlier(cwd, events, folder=None):
    """The chat so far as a short text file (prompts, replies, the steps' names), for a chat
    continued in a new session: Claude reads it only when the last prompts aren't enough.
    Returns its path, or "" if it couldn't be written."""
    lines, steps = ["# Earlier chat on this project", ""], []

    def flush():
        if steps:
            lines.extend([f"(steps: {', '.join(dict.fromkeys(steps))})", ""])
            steps.clear()

    for e in events:
        kind, text = e.get("kind"), (e.get("text") or "").strip()
        if kind == "tool":
            steps.append(e.get("name", ""))
            continue
        if kind == "user":
            flush()
            lines.extend(["## User", text, ""])
        elif kind == "text" and text:
            flush()
            lines.extend(["Claude: " + text, ""])
        elif kind in ("review", "plan") and e.get("path"):
            flush()
            lines.extend([f"({'Design review' if kind == 'review' else 'Block plan'}: {e['path']})", ""])
    flush()
    path = earlier_path(cwd, folder)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    except OSError:
        return ""
    return path


def kept(events):
    """The events worth saving: the latest, and the user's own messages before them."""
    old = [e for e in events[:-MAX_EVENTS] if e.get("kind") == "user"]
    # The very first says what the chat is about.
    return old[:1] + old[1:][-(MAX_OLD_PROMPTS - 1):] + events[-MAX_EVENTS:]


def save(cwd, session_id, events, folder=None):
    path = chat_path(cwd, folder)
    try:
        if not session_id and not events:
            if os.path.exists(path):
                os.remove(path)
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"cwd": cwd, "session_id": session_id, "events": kept(events)}, f)
            os.replace(tmp, path)  # a crash mid-write never leaves a half-written chat
        for old in _old_paths(cwd, folder):
            if os.path.exists(old):
                os.remove(old)  # carried over into this chat (or cleared with +)
    except OSError:
        pass  # the chat still works; it just won't be there next time
