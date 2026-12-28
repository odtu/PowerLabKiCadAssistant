"""The user's git clone of odtu/PowerLabKiCadLibraries: sync and contribute.

Sync is a read-only, anonymous `git fetch` from the public repo. Contributions go
out only when the user presses Share and confirms; they become a pull request from
the user's own GitHub fork, made with the user's own GitHub login (gh). Only files
under symbols/, footprints/ and 3dmodels/ are ever included.
"""

import json
import os
import re
import shutil
import tempfile
import time

from . import config
from .common import find_gh, run_quiet

LIBRARY_DIRS = ("symbols", "footprints", "3dmodels")
STANDARDS = os.path.join("HowToCreateNewDesign", "DesignRules.md")
CHECKER = os.path.join("tools", "check_library.py")
DATASHEET_LISTS = "footprints/datasheet_checks/"  # <Library>.json: pads read from the maker's drawings
PIN_LISTS = "symbols/datasheet_checks/"  # <Library>.json: pin tables read from the maker's documents
KICAD_CONFIG = config.KICAD_CONFIG


def git(path, *args, env=None, timeout=120):
    return run_quiet(["git", "-C", path, *args], timeout=timeout, extra_env=env)


def library_context():
    """Instructions for Claude whenever it works on library parts."""
    path = config.library_path()
    if not path:
        return ""
    return "\n".join([
        f"The METU PowerLab KiCad library is a git clone at: {path}",
        f"Before creating or changing any library symbol, footprint or 3D model, read "
        f"{os.path.join(path, STANDARDS)} and follow it exactly (naming, fields, reference "
        "prefixes, footprint pad and drawing rules, symbol style).",
        "Draw a microcontroller, DSP, FPGA or any IC with more than about 40 pins as a "
        "multi-unit symbol, one unit per function (power and ground, clock and reset, debug, "
        "analog, comparators, GPIO/peripheral banks), never as one big block.",
        "One symbol per orderable part: its Value is the plain value (22 µF) and ratings, MPN "
        "and distributor numbers are fields of their own, never part of the Value.",
        "Put new or changed parts in that clone: symbols/<Library>.kicad_sym, "
        "footprints/<Library>.pretty/<Footprint>.kicad_mod, 3D models under "
        "3dmodels/powerlab.3dshapes/<Category>/<Subcategory>/, referenced as "
        "${METUPOWERLAB_3D}/<Category>/<Subcategory>/<file>.step.",
        "Every footprint you add or change needs an entry in "
        f"{os.path.join(path, 'footprints', 'datasheet_checks')}{os.sep}<Library>.json, or the lab's "
        "check and the pull request fail (DesignRules.md, 'Datasheet check', has the format). Load the "
        "powerlab-datasheet-lookup skill, open the maker's package or land pattern drawing for the exact "
        "part and read each pad's number and position from the rendered page; write the entry from that "
        "reading before you look at the footprint's own numbers, never from the footprint, a script's "
        "output or a ready-made footprint. Watch for bottom views (mirror them) and for pin 1. If the "
        "check reports a difference, look at the drawing again and fix whichever is wrong. If you can't "
        "get the drawing, tell the user the footprint isn't checked; don't make an entry up.",
        "A new part on a footprint that already exists: compare its own drawing with that footprint "
        "before linking it. Makers number the same package differently (crystals, SOT-23).",
        "Every symbol with named pins, and every IC, transistor, diode, LED and crystal, needs an entry in "
        f"{os.path.join(path, 'symbols', 'datasheet_checks')}{os.sep}<Library>.json (DesignRules.md, "
        "'Pin table check', has the format): all pin numbers and names of the exact package, read from the "
        "maker's pin table on the rendered page, never copied from the symbol or a ready-made one. The "
        "check compares the symbol with it; on a difference, look at the page again and fix whichever is "
        "wrong. Look at bars (active low), pin types and diode polarity yourself: the check doesn't see "
        "them. If the clone has no such folder yet, it needs a sync first.",
        "After changing library parts, run the check with KiCad's Python on the changed files: "
        f"{CHECKER} <files>, in the clone.",
        "Register a new library in KiCad's global tables with the path variables, e.g. "
        "${METUPOWERLAB_SYMBOLS}/<Library>.kicad_sym and ${METUPOWERLAB_FOOTPRINTS}/<Library>.pretty, "
        "never with an absolute path.",
        "Don't commit, push or open pull requests yourself: the user shares library changes "
        "with the panel's Share button, which runs the lab's standards check first.",
    ])


class Status:
    def __init__(self, ok=True, behind=0, changes=None, error=""):
        self.ok, self.behind, self.changes, self.error = ok, behind, changes or [], error

    def as_dict(self):
        return {"ok": self.ok, "behind": self.behind, "changes": self.changes, "error": self.error}


def changed_files(path, dirs=LIBRARY_DIRS):
    """Library files that differ from the last synced version (added, modified, deleted).
    `dirs=()`: every file in the clone, not only the library folders."""
    # -z: NUL-separated and never quoted; a rename is "R  new\0old\0".
    code, out = git(path, "status", "--porcelain=v1", "-z", "-uall", "--", *dirs)
    if code != 0:
        return []
    files, entries = [], out.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        if status[0] in "RC":
            i += 1  # skip the rename's original path
        files.append({"status": status.strip() or "?", "path": entry[3:]})
    return files


def status(fetch=True):
    """Compare the clone with GitHub. Runs git (network) — call from a worker thread."""
    path = config.library_path()
    if not path:
        return Status(ok=False, error="no library clone configured")
    if fetch:
        code, out = git(path, "fetch", "--quiet", "origin")
        if code != 0:
            return Status(ok=False, changes=changed_files(path), error="couldn't reach GitHub")
    code, out = git(path, "rev-list", "--count", "HEAD..origin/main")
    behind = int(out) if code == 0 and out.isdigit() else 0
    return Status(behind=behind, changes=changed_files(path))


def same_as_upstream(path, rel):
    """True if the working-tree file has exactly the content GitHub's main has.
    Compares blob hashes, so it works for untracked files too (issue #4: `git diff`
    against a commit goes through the index and calls untracked files different)."""
    full = os.path.join(path, rel)
    if not os.path.isfile(full):
        return False
    code, upstream = git(path, "rev-parse", "--verify", "--quiet", f"origin/main:{rel}")
    if code != 0:
        return False  # GitHub doesn't have this file
    code, local = git(path, "hash-object", "--", rel)  # applies the repo's line-ending rules
    return code == 0 and local.strip() == upstream.strip()


def _drop_merged(path):
    """Local edits that GitHub already has (e.g. your own share, now merged) are dropped."""
    for item in changed_files(path):
        if same_as_upstream(path, item["path"]):
            full = os.path.join(path, item["path"])
            if item["status"] == "??":
                os.remove(full)  # untracked: the pull brings the identical file back
            else:
                git(path, "checkout", "--", item["path"])


def _own_commits(path):
    """True if the clone has commits GitHub's main doesn't (no fast-forward possible)."""
    return git(path, "merge-base", "--is-ancestor", "HEAD", "origin/main")[0] == 1


def blocking_files(path):
    """Files edited (or new) in the clone that the update changes too, anywhere in the
    clone. These stop the fast-forward; other local edits are simply kept."""
    code, out = git(path, "diff", "--name-only", "-z", "HEAD", "origin/main")
    if code != 0:
        return []
    upstream = set(filter(None, out.split("\0")))
    return sorted(f["path"] for f in changed_files(path, ()) if f["path"] in upstream)


def update():
    """Fast-forward the clone to GitHub's main. Local edits that GitHub already has
    (e.g. your own merged contribution) are dropped first. Returns (True, new libraries),
    (False, {"blocked": paths}) when local edits to files the update changes stop it
    (the panel offers set_aside), or (False, message)."""
    path = config.library_path()
    code, out = git(path, "fetch", "--quiet", "origin")  # compare against GitHub as it is now
    if code != 0:
        return False, f"Couldn't update the library: GitHub couldn't be reached ({error_line(out)})."
    _drop_merged(path)
    if _own_commits(path):
        return False, ("Couldn't update: your library copy has commits that aren't on GitHub's "
                       "main. Ask Claude to help resolve it.")
    blocked = blocking_files(path)
    if blocked:
        return False, {"blocked": blocked}
    code, out = git(path, "pull", "--ff-only", "--quiet", "origin", "main")
    if code != 0:
        return False, f"Couldn't update the library: {error_line(out)}"
    added = register_new_libraries(path)
    return True, added


def set_aside():
    """Issue #87: edits that block the update can't always be shared. Copy them to a
    backup folder beside the clone, then put those files back as last synced, so update()
    can go ahead. Nothing is put back unless every copy succeeded. Returns the folder
    ("" when nothing was in the way)."""
    path = config.library_path()
    git(path, "fetch", "--quiet", "origin")
    _drop_merged(path)
    if _own_commits(path):
        return ""
    files = blocking_files(path)
    if not files:
        return ""
    root = os.path.normpath(path)
    backup = os.path.join(root + "-backup", time.strftime("%Y%m%d-%H%M%S"))
    for rel in files:
        src = os.path.join(root, rel)
        if os.path.isfile(src):  # a local deletion has nothing to keep
            dst = os.path.join(backup, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
    for rel in files:
        if git(path, "cat-file", "-e", f"HEAD:{rel}")[0] == 0:
            code, out = git(path, "checkout", "HEAD", "--", rel)
            if code != 0:
                raise RuntimeError(f"Couldn't restore {rel}: {error_line(out)}")
        else:  # new here (untracked or only staged); the update brings GitHub's copy
            git(path, "rm", "-q", "--cached", "--ignore-unmatch", "--", rel)
            if os.path.isfile(os.path.join(root, rel)):
                os.remove(os.path.join(root, rel))
    return backup


def _table_names(table):
    try:
        with open(table, encoding="utf-8") as f:
            return set(re.findall(r'\(name\s+"([^"]+)"\)', f.read())), True
    except OSError:
        return set(), False


def _append_entries(table, entries):
    with open(table, encoding="utf-8") as f:
        text = f.read().rstrip()
    if not text.endswith(")"):
        return
    body = "".join(f'  (lib (name "{n}")(type "KiCad")(uri "{u}")(options "")(descr "METU PowerLab"))\n'
                   for n, u in entries)
    with open(table, "w", encoding="utf-8") as f:
        f.write(text[:-1].rstrip() + "\n" + body + ")\n")


def register_new_libraries(path):
    """Add libraries that exist in the clone but not in KiCad's global tables.
    KiCad picks them up after a restart. Returns the names added."""
    added = []
    for kind, folder, suffix, var, table in (
        ("sym", "symbols", ".kicad_sym", "METUPOWERLAB_SYMBOLS", "sym-lib-table"),
        ("fp", "footprints", ".pretty", "METUPOWERLAB_FOOTPRINTS", "fp-lib-table"),
    ):
        table_path = os.path.join(KICAD_CONFIG, table)
        names, ok = _table_names(table_path)
        if not ok:
            continue
        entries = []
        for item in sorted(os.listdir(os.path.join(path, folder))):
            if item.endswith(suffix):
                name = item[: -len(suffix)]
                if name not in names:
                    entries.append((name, "${%s}/%s" % (var, item)))
        if entries:
            _append_entries(table_path, entries)
            added += [n for n, _ in entries]
    return added


def path_variables_ok():
    """True if KiCad's METUPOWERLAB_* path variables point into the clone."""
    path = config.library_path()
    try:
        with open(os.path.join(KICAD_CONFIG, "kicad_common.json"), encoding="utf-8") as f:
            env = json.load(f).get("environment", {}).get("vars", {}) or {}
    except (OSError, ValueError):
        return False
    norm = lambda p: os.path.normcase(os.path.normpath(p or ""))
    return norm(env.get("METUPOWERLAB_SYMBOLS")) == norm(os.path.join(path, "symbols"))


# ---- contributing --------------------------------------------------------

def gh_login():
    gh = find_gh()
    if not gh:
        return None
    code, out = run_quiet([gh, "api", "user", "--jq", ".login"], timeout=20)
    return out.strip() if code == 0 and out.strip() else None


def run_checker(path, files):
    """The library repo's own standards check on the changed files, if it has one."""
    checker = os.path.join(path, CHECKER)
    targets = sorted({_check_target(f["path"]) for f in files if f["status"] != "D"} - {""})
    if not os.path.isfile(checker) or not targets:
        return None
    python = config.kicad_python()
    code, out = run_quiet([python, checker, *targets], cwd=path, timeout=300)
    return {"passed": code == 0, "output": out[-6000:]}


def _check_target(rel):
    if rel.endswith(".kicad_sym") or rel.endswith(".kicad_mod"):
        return rel
    if rel.startswith((DATASHEET_LISTS, PIN_LISTS)) and rel.endswith(".json"):
        return rel
    return ""


def with_datasheet_lists(chosen, changed):
    """The chosen files, plus the changed datasheet list of every chosen footprint and symbol
    library: without its entry the pull request's check fails."""
    have = {f["path"] for f in chosen}
    lists = {DATASHEET_LISTS + f["path"].split("/")[1][:-len(".pretty")] + ".json"
             for f in chosen if f["path"].endswith(".kicad_mod")}
    lists |= {PIN_LISTS + f["path"].split("/")[-1][:-len(".kicad_sym")] + ".json"
              for f in chosen if f["path"].endswith(".kicad_sym")}
    return chosen + [f for f in changed if f["path"] in lists - have]


def build_commit(path, paths, message, login):
    """A commit = HEAD + exactly `paths` from the working tree, built in a private index,
    so the user's checkout, branch and staged changes are untouched. Returns (ok, sha-or-error)."""
    index = os.path.join(tempfile.gettempdir(), f"powerlab-share-{os.getpid()}-{time.time_ns()}.index")
    env = {"GIT_INDEX_FILE": index}
    try:
        if git(path, "read-tree", "HEAD", env=env)[0] != 0:
            return False, "Couldn't prepare the commit (read-tree failed)."
        code, out = git(path, "add", "-A", "--", *paths, env=env)
        if code != 0:
            return False, f"Couldn't stage the files: {out[-300:]}"
        code, tree = git(path, "write-tree", env=env)
        if code != 0:
            return False, "Couldn't prepare the commit (write-tree failed)."
    finally:
        if os.path.exists(index):
            os.remove(index)
    identity = None
    if git(path, "config", "user.email")[0] != 0:  # no git identity: use the GitHub noreply one
        email = f"{login}@users.noreply.github.com"
        identity = {"GIT_AUTHOR_NAME": login, "GIT_COMMITTER_NAME": login,
                    "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_EMAIL": email}
    code, commit = git(path, "commit-tree", tree.strip(), "-p", "HEAD", "-m", message, env=identity)
    if code != 0:
        return False, f"Couldn't create the commit: {commit[-300:]}"
    return True, commit.strip()


def error_line(output):
    """The line that says what went wrong. gh prints the error first and its usage text
    after it, so the end of the output (what this used to show) is just usage."""
    for line in output.splitlines():
        line = line.strip()
        if line and not line.startswith(("Usage:", "Flags:", "-", "Create a fork")):
            return line[:300]
    return output.strip()[:300] or "unknown error"


def contribute(title, description, files, login):
    """Open a PR to the lab library with exactly `files`. Runs git + gh (network):
    call from a worker thread. Returns (ok, url-or-error)."""
    path = config.library_path()
    gh = find_gh()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    branch = f"library/{login}-{stamp}"
    paths = [f["path"] for f in files]

    # No --remote flag: gh rejects it whenever a repository argument is given (issue #2).
    code, out = run_quiet([gh, "repo", "fork", config.LIBRARY_REPO, "--clone=false"], timeout=120)
    if code != 0 and "already exists" not in out:
        return False, f"Couldn't create your fork: {error_line(out)}"
    repo_name = config.LIBRARY_REPO.split("/")[1]
    fork_url = f"https://github.com/{login}/{repo_name}.git"

    ok, commit = build_commit(path, paths, f"{title}\n\n{description}".strip(), login)
    if not ok:
        return False, commit

    # gh's credentials for this one push only; the user's git config isn't changed.
    helper = "!\"%s\" auth git-credential" % gh.replace("\\", "/")
    code, out = git(path, "-c", "credential.helper=", "-c", f"credential.helper={helper}",
                    "push", fork_url, f"{commit}:refs/heads/{branch}", timeout=300)
    if code != 0:
        return False, f"Couldn't push to your fork: {error_line(out)}"

    body = (f"{description}\n\n**Files**\n" + "\n".join(f"- `{p}`" for p in paths) +
            "\n\nShared from PowerLab KiCad Assistant. Please check against "
            "`HowToCreateNewDesign/DesignRules.md`.")
    code, out = run_quiet([gh, "pr", "create", "-R", config.LIBRARY_REPO, "--base", "main",
                           "--head", f"{login}:{branch}", "--title", title, "--body", body], timeout=120)
    if code != 0:
        return False, f"Pushed, but couldn't open the pull request: {error_line(out)}"
    url = out.strip().splitlines()[-1]
    return True, url
