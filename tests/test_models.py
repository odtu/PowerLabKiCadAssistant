"""The model picker: family aliases that run the newest model, and an effort per model."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:
    import wx  # noqa: F401
except ImportError:  # outside KiCad: the stand-ins test_assistant also uses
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

from powerlab_assistant import models, panel, usage  # noqa: E402


def effort(model, settings):
    return panel.ClaudePanel.effort.fget(types.SimpleNamespace(model=model, settings=settings))


class AliasTests(unittest.TestCase):
    def test_picker_passes_family_aliases(self):
        self.assertEqual(panel.DEFAULT_MODEL, "opus")
        self.assertEqual([m[0] for m in panel.MODELS if m[0]], list(models.ALIASES))

    def test_label_shows_the_version_last_reported(self):
        resolved = {"opus": "claude-opus-5-5", "fable": "claude-fable-5-2"}
        self.assertEqual(models.label("opus", resolved), "Opus 5.5")
        self.assertEqual(models.label("fable", resolved), "Fable 5.2")
        self.assertEqual(models.label("sonnet", resolved), "Sonnet")  # no run with it yet
        self.assertEqual(models.pretty("claude-haiku-4-5-20251001"), "Haiku 4.5")
        self.assertEqual(models.pretty("claude-opus-5-5[1m]"), "Opus 5.5")
        self.assertEqual(models.pretty("something-else"), "something-else")

    def test_settings_from_before_aliases_count_as_their_family(self):
        self.assertEqual(models.alias_of("claude-fable-5-1"), "fable")
        self.assertEqual(models.alias_of("claude-haiku-4-5-20251001"), "haiku")
        self.assertEqual(models.alias_of("opus"), "opus")
        self.assertEqual(models.alias_of(""), "")

    def test_usage_finds_the_main_model_of_an_alias(self):
        result = {"modelUsage": {"claude-haiku-5-5": {"outputTokens": 900},
                                 "claude-opus-5-5": {"outputTokens": 100}}}
        self.assertEqual(usage.models(result, "opus"), ("claude-opus-5-5", ["claude-haiku-5-5"]))


class NewModelTests(unittest.TestCase):
    """Opus 5.6 comes with Claude Code 2.1.354: an older one's `opus` alias runs Opus 5.5."""

    def test_picker_forgets_the_old_version_after_a_panel_update(self):
        settings = {"resolved": {"opus": "claude-opus-5-5", "haiku": "claude-haiku-4-5-20251001"}}
        self.assertTrue(models.forget_versions(settings, "1.8.0"))
        self.assertEqual(models.label("opus", settings["resolved"]), "Opus")
        self.assertEqual(effort("haiku", settings), "")  # Haiku 4.5 still gets no effort
        settings["resolved"]["opus"] = "claude-opus-5-6"  # the next message's init reports it
        self.assertFalse(models.forget_versions(settings, "1.8.0"))
        self.assertEqual(models.label("opus", settings["resolved"]), "Opus 5.6")

    def run_ps(self, before, after, update=True, updates=True):
        """install.ps1's functions with a stand-in claude.cmd: (output, was it updated?)."""
        with open(os.path.join(ROOT, "install.ps1"), encoding="utf-8") as f:
            text = f.read()
        wanted = re.search(r'(?m)^\$ClaudeWanted = ".*"$', text).group(0)
        functions = "\n".join(re.search(rf"(?ms)^function {name}\b.*?^\}}", text).group(0)
                              for name in ("Get-ClaudeVersion", "Update-Claude"))
        with tempfile.TemporaryDirectory() as tmp:
            claude, state = os.path.join(tmp, "claude.cmd"), os.path.join(tmp, "updated")
            with open(claude, "w") as f:
                f.write("@echo off\n"
                        f'if "%1"=="update" (echo x> "{state}" & exit /b {0 if updates else 1})\n'
                        f'if exist "{state}" echo {after}\nif not exist "{state}" echo {before}\n')
            script = os.path.join(tmp, "t.ps1")
            with open(script, "w") as f:
                f.write('$ErrorActionPreference = "Stop"\n' + wanted + "\n"
                        "function Ok($t) { Write-Host \"OK $t\" }\n"
                        "function Warn($t) { Write-Host \"WARN $t\" }\n"
                        "function Ask($q) { Write-Host \"ASK $q\"; return $false }\n"
                        f"$Update = ${str(update).lower()}\n$Claude = '{claude}'\n"
                        + functions + "\nUpdate-Claude\nWrite-Host DONE\n")
            run = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                                 capture_output=True, text=True, timeout=120)
            self.assertIn("DONE", run.stdout, run.stdout + run.stderr)
            return run.stdout, os.path.exists(state)

    @unittest.skipUnless(sys.platform == "win32", "PowerShell")
    def test_installer_updates_an_old_claude_code(self):
        out, updated = self.run_ps("2.1.325 (Claude Code)", "2.1.358 (Claude Code)")
        self.assertTrue(updated)
        self.assertIn("OK Claude Code updated to 2.1.358", out)
        self.assertFalse(self.run_ps("2.1.354 (Claude Code)", "")[1])  # new enough
        self.assertFalse(self.run_ps("no idea", "")[1])
        out, updated = self.run_ps("2.1.325 (Claude Code)", "", update=False)
        self.assertIn("ASK Claude Code 2.1.325", out)  # a normal install asks first
        self.assertFalse(updated)
        out, _ = self.run_ps("2.1.325", "2.1.325", updates=False)  # updates blocked or offline
        self.assertIn("WARN Claude Code is still at 2.1.325", out)

    def test_install_sh_does_the_same(self):
        with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('ok "Claude Code at $CLAUDE"\nupdate_claude\n', text)
        bash = shutil.which("bash")
        if sys.platform == "win32" or not bash:
            return
        functions = "claude_version() {" + text.split("claude_version() {", 1)[1].split("temp_file() {", 1)[0]
        wanted = next(line for line in text.splitlines() if line.startswith("CLAUDE_WANTED="))
        for before, after, says in (("2.1.325 (Claude Code)", "2.1.358 (Claude Code)", "OK Claude Code updated to 2.1.358"),
                                    ("2.1.354 (Claude Code)", "", ""), ("no idea", "", ""),
                                    ("2.1.325", "2.1.325", "WARN Claude Code is still at 2.1.325")):
            with self.subTest(before=before, after=after), tempfile.TemporaryDirectory() as tmp:
                claude, state = os.path.join(tmp, "claude"), os.path.join(tmp, "updated")
                with open(claude, "w") as f:
                    f.write(f"#!/bin/bash\nif [ \"$1\" = update ]; then touch '{state}'; exit 1; fi\n"
                            f"if [ -e '{state}' ]; then echo '{after}'; else echo '{before}'; fi\n")
                os.chmod(claude, 0o755)
                script = (f"set -euo pipefail\nROOT='{ROOT}'\nCLAUDE='{claude}'\n{wanted}\n"
                          'ok() { echo "OK $*"; }\nwarn() { echo "WARN $*"; }\nask() { return 0; }\n'
                          + functions + "\nupdate_claude\necho DONE\n")
                run = subprocess.run([bash, "-c", script], capture_output=True, text=True)
                self.assertIn("DONE", run.stdout, run.stdout + run.stderr)
                self.assertIn(says, run.stdout)
                self.assertEqual(os.path.exists(state), bool(says))


class EffortTests(unittest.TestCase):
    def test_each_model_keeps_its_own(self):
        settings = {"efforts": {"opus": "xhigh", "sonnet": "low"}}
        self.assertEqual(effort("opus", settings), "xhigh")
        self.assertEqual(effort("sonnet", settings), "low")

    def test_untouched_model_starts_from_the_old_setting_or_high(self):
        self.assertEqual(effort("fable", {"effort": "medium"}), "medium")
        self.assertEqual(effort("fable", {}), "high")
        self.assertEqual(effort("opus", {"efforts": {"opus": "bogus"}}), "high")

    def test_haiku_4_5_takes_no_effort(self):
        self.assertEqual(panel.model_efforts("claude-haiku-4-5-20251001"), ())
        self.assertEqual(panel.model_efforts("claude-opus-5-5"), panel.EFFORTS)
        old = {"resolved": {"haiku": "claude-haiku-4-5-20251001"}, "effort": "max"}
        self.assertEqual(effort("haiku", old), "")
        items = {i["id"]: i for i in panel.model_items(old["resolved"])}
        self.assertEqual(items["haiku"]["efforts"], [])
        self.assertEqual(items["opus"]["efforts"], list(panel.EFFORTS))

    def test_effort_is_passed_only_when_the_model_takes_one(self):
        with open(os.path.join(ROOT, "plugin", "powerlab_assistant", "panel.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertIn('        if self.effort:  # read at every message', source)


class PinTests(unittest.TestCase):
    def test_floating_follows_the_pin(self):
        with open(os.path.join(ROOT, "plugin", "powerlab_assistant", "panel.py"), encoding="utf-8") as f:
            source = f.read()
        # Windows keeps floating by default; macOS doesn't, until the pin is turned on.
        self.assertIn('on_top = config.settings().get("on_top", config.IS_WINDOWS)', source)
        self.assertIn("(wx.STAY_ON_TOP if on_top else 0)", source)
        self.assertNotIn("wx.DEFAULT_FRAME_STYLE | wx.STAY_ON_TOP |", source)
        self.assertTrue(callable(getattr(panel.ClaudePanel, "msg_on_top", None)))

    def test_header_has_the_pin(self):
        with open(os.path.join(ROOT, "plugin", "powerlab_assistant", "panel.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn('id="pin-btn"', html)
        self.assertIn("post({type:'on_top'", html)


class BoardSyncedTests(unittest.TestCase):
    def check(self, tool, result):
        import json
        return panel.kicad_has_board_file(tool, [{"type": "text", "text": json.dumps(result)}])

    def test_kicad_saved_or_reloaded_the_board(self):
        live = {"success": True, "_backend": "ipc", "_realtime": True}
        self.assertTrue(self.check("mcp__kicad__save_board", live))
        self.assertTrue(self.check("mcp__kicad__sync_schematic_to_board", dict(live, liveNote="reloaded")))

    def test_anything_else_is_not(self):
        live = {"success": True, "_backend": "ipc", "_realtime": True}
        self.assertFalse(self.check("mcp__kicad__move_component", live))  # only in KiCad's memory
        self.assertFalse(self.check("mcp__kicad__save_board", dict(live, _realtime=False)))
        self.assertFalse(self.check("mcp__kicad__save_board", dict(live, success=False)))
        self.assertFalse(self.check("mcp__kicad__edit_component", dict(
            live, liveNote="x", warnings=["Saved to the board file, but KiCad did not reload it"])))
        self.assertFalse(panel.kicad_has_board_file("mcp__kicad__save_board", "not json"))


if __name__ == "__main__":
    unittest.main()
