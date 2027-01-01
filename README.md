<div align="center">

<img src="docs/images/logo.png" alt="METU Power Lab logo" width="96">

# PowerLab KiCad Assistant

**Claude in a KiCad side panel: libraries, placement, routing and design reviews, the METU Power Lab way.**

[![KiCad 10](https://img.shields.io/badge/KiCad-10.0%2B-314CB0?logo=kicad&logoColor=white)](https://www.kicad.org/)
[![Windows | macOS | Linux](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-0078D4)](#requirements)
[![Version](https://img.shields.io/badge/version-1.8.1-2ea44f)](plugin/powerlab_assistant/config.py)
[![Tests](https://github.com/odtu/PowerLabKiCadAssistant/actions/workflows/tests.yml/badge.svg)](https://github.com/odtu/PowerLabKiCadAssistant/actions/workflows/tests.yml)
[![License: CERN-OHL-S-2.0](https://img.shields.io/badge/license-CERN--OHL--S--2.0-blue)](LICENSE)

[Install](#install) · [Use](#use) · [Privacy](#privacy-what-goes-where) · [Report a problem](#reporting-problems)

🌐 **19 languages** for the panel and Claude's replies:<br>
English · Türkçe · 简体中文 · 繁體中文 · Deutsch · Français · Español · Português (Brasil) · Italiano · Polski · Русский · Українська · العربية · فارسی · हिन्दी · 日本語 · 한국어 · Tiếng Việt · Bahasa Indonesia

</div>

---

A side panel for **KiCad 10** that lets you ask Claude to do things in your design: create symbol and footprint libraries to the METU Power Lab standard, place and route boards by the lab's rules and review them, run ERC/DRC and explain the results, render 3D views, export fabrication files, and edit schematics and boards.

It runs [Claude Code](https://docs.claude.com/claude-code) on your computer with your own Claude account, and gives it KiCad tools through [KiCAD-MCP-Server](https://github.com/mixelpixx/KiCAD-MCP-Server).

> **Early version.** Windows, macOS (newer) and Linux (newest), KiCad 10 only. Expect rough edges and please [report problems](#reporting-problems).

![The PowerLab Assistant panel: suggestions and library updates; autorouting with a rendered board view; checking a footprint against an attached datasheet](docs/images/panel-overview.png)

<sub>Example sessions (illustrative). Left: start screen with suggestions and a library update. Middle: Claude routes the board, then renders and checks it. Right: a question about an attached datasheet, with another file ready to send. The board is the lab's open-source [Voltage Sensor Card](https://github.com/odtu/Powerlab/tree/master/Hardware/Voltage-Sensor-Board).</sub>

## What it looks like

**1. Placement starts with a block plan.** Claude draws the board's functional blocks on its outline and asks before it places anything. You can drag blocks, turn them or move them to the other side; then it places the parts block by block.

![Placement of a round 4-layer motor-drive test board: parts piled beside the board, the block plan fades in, then each block's parts move into place](docs/images/placement.gif)

<p align="center"><img src="docs/images/block-plan.png" width="70%" alt="The block plan card in the panel: the round board with its blocks, top side solid and bottom side hatched, the gate-drive links with their lengths, and the block list"></p>

**2. Routing by hand, by the lab rules.** Claude routes in KiCad itself: power and gate drive first, 45° tracks, pads entered at their centres, GND pours kept whole and GND stitching vias last. `check_routing` and DRC check each step.

![A 2-layer ESP32 test board routed by Claude by hand, drawn connection by connection from the ratsnest, then the GND pours: 43 nets, 60 vias](docs/images/routing-by-hand.gif)

**3. Then it reviews its own work.** DRC, the lab rules and a 233-rule review handbook. Claude fixes what it can, checks again, and writes a review with what's left for you, saved as a PDF in your project.

<sub>The animations draw each board's finished parts and tracks in order; they show the result, not the time it took.</sub>

<details>
<summary><b>The PowerLab router</b></summary>

The lab's own router follows a routing plan made from the schematic, which Claude shows you first: gate drive, switch nodes, PWM and clocks keep their room; power and sense lines next; test points and LEDs give way. It checks every pin's way out, routes all nets at once and negotiates the overlaps, draws 45° tracks with pads entered at their centres and buses as bundles, and lets DRC have the last word: a join that would add a DRC error is left for Claude to route by hand. It never moves parts.

![The same ESP32 board routed by Claude by hand and by the PowerLab router. By hand: 60 vias, 6 sharp corners, 15 off-centre pad entries, GND pours in 9 + 3 pieces. Router: 30 vias, 0 sharp corners, 3 off-centre pad entries, GND pours in 3 + 2 pieces](docs/images/hand-vs-router.png)

<sub>The numbers come from `tools/route_quality.py` (signal nets).</sub>

</details>

---

## ⚠️ Read this first

**AI makes mistakes.** Claude can get pinouts, footprints, pad sizes, ratings or connections wrong while sounding certain. Treat everything it produces as a draft:

- Check parts against the manufacturer datasheet.
- Run ERC and DRC yourself.
- Review the 3D view and the fabrication outputs before you order a board.

**It edits your files.** Claude changes schematic, board and library files directly. Keep your projects in git (or keep backups) so you can undo.

**Your design data goes to Anthropic.** Your messages, and any project files Claude reads, are processed by Anthropic under *your* Claude account and its terms. Don't use the assistant on designs that your NDA, employer or customer doesn't allow you to share with an AI service.

## Privacy: what goes where

| Data | Where it goes | When |
|---|---|---|
| Your messages and the project files Claude reads | Anthropic, under your Claude account | Every time you send a message |
| Library parts you choose to share | A pull request to [odtu/PowerLabKiCadLibraries](https://github.com/odtu/PowerLabKiCadLibraries), from your GitHub account | Only when you press **Share** and confirm the file list |
| Problem reports | A **public** issue on this repository | Only when you press **Submit** after reviewing the report |
| Library updates | Anonymous read from GitHub (`git fetch`) | When the panel opens, at most every 10 minutes |
| Plugin update check | Anonymous read from GitHub of the version number on this repository's stable branch; when it's newer, of that release's notes | When the panel opens or is shown, at most every 5 minutes |
| Datasheet downloads | The part's maker, or LCSC for its copy: the PDF's address, which names the part | When Claude gets a datasheet that isn't in your datasheet library yet |
| Catalogue searches | [jlcsearch](https://jlcsearch.tscircuit.com) (tscircuit's free index of the LCSC/JLCPCB catalogue): the search words or parameters, e.g. "100V mosfet" | When Claude looks for candidate parts |
| Digi-Key searches | [Digi-Key's API](https://developer.digikey.com), under your own API app: the search words or part numbers | When Claude looks for candidate parts, only if you put Digi-Key API keys in the server's `.env` |
| Mouser searches | [Mouser's Search API](https://www.mouser.com/api-search/), with your own API key: the search words or part numbers | When Claude looks for candidate parts, only if you put `MOUSER_API_KEY` in the server's `.env` |
| Farnell searches | [element14's Product Search API](https://partner.element14.com), with your own API key: the search words or part numbers and the store | When Claude looks for candidate parts, only if you put `FARNELL_API_KEY` in the server's `.env` |

**Nothing else is sent to METU Power Lab.** The panel has no analytics, telemetry or tracking.

Problem reports contain versions, the error and the panel's own stack trace. They **never** contain:

- project, board or sheet names
- part references or values, net names
- file contents or paths (replaced with placeholders)
- your messages or Claude's replies
- your selection or clipboard

**Stays on your computer:**

- your Claude login and your GitHub login (if you use one)
- the panel's settings (`%APPDATA%\PowerLabKiCadAssistant`; on macOS `~/Library/Application Support/PowerLabKiCadAssistant`, on Linux `~/.config/PowerLabKiCadAssistant`)
- your conversation history (`%USERPROFILE%\.claude`, and the panel's copy in `%APPDATA%\PowerLabKiCadAssistant\chats`)
- design reviews and their PDFs (`design-review\` in your project; Microsoft Edge prints the PDF on your computer, offline; on macOS and Linux Edge, Chrome, Chromium or Brave), and other documents you ask Claude for as a PDF (`documents\`, printed the same way)

The repository contains no API keys or tokens. Each user signs in with their own accounts.

## Requirements

- Windows 10 or 11, or macOS 11 or newer (Apple silicon or Intel; see [Install on macOS](#install-on-macos)), or Linux (see [Install on Linux](#install-on-linux))
- [KiCad 10](https://www.kicad.org/download/windows/)
- A Claude account with Claude Code access (a paid Claude plan or an Anthropic API account)
- [Git](https://git-scm.com/download/win): `winget install --id Git.Git -e`
- [Node.js](https://nodejs.org/) 18 or newer: `winget install --id OpenJS.NodeJS.LTS -e`
- Optional: a GitHub account, to share library parts and file reports with one click

## Install

1. Close KiCad.
2. Download this repository (green **Code** button → **Download ZIP**, then unzip) or `git clone https://github.com/odtu/PowerLabKiCadAssistant`.
3. In PowerShell, in that folder:

   ```powershell
   powershell -ExecutionPolicy Bypass -File install.ps1
   ```

   The installer asks before every step. It will:

   - Install Claude Code with Anthropic's official installer, if you don't have it yet.
   - Download KiCAD-MCP-Server at a tested version, build it, and install its Python packages into KiCad's own Python. No admin rights are needed.
   - Copy the panel into your KiCad 10 folder.
   - Clone the METU Power Lab library and point KiCad's `METUPOWERLAB_*` paths at it. Your KiCad settings are backed up first.
   - Turn on KiCad's API server, which the panel needs.
   - Optionally install GitHub CLI and sign you in.

   If you already have a clone of the library, add `-LibraryPath D:\path\to\PowerLabKiCadLibraries`.

4. Sign in to Claude Code once: run `claude` in a terminal, follow the login, then type `/exit`.
5. In the **Schematic Editor**, go to **Preferences → Preferences → Schematic Editor → Toolbars**. Add **IPC/Scripting plugins** to the **Top main** toolbar. KiCad doesn't show plugin buttons there by default.

To remove it later, run `uninstall.ps1`.

### Install on macOS

1. Install [KiCad 10 for macOS](https://www.kicad.org/download/macos/), start it once and quit it (**KiCad → Quit KiCad**), so it writes its settings. KiCad.app can be anywhere: the installer finds it (or pass `--kicad-app /path/to/KiCad.app`).
2. Install Git (`xcode-select --install`) and [Node.js](https://nodejs.org/) 18 or newer (`brew install node`).
3. `git clone https://github.com/odtu/PowerLabKiCadAssistant` anywhere (it doesn't have to be next to KiCad), then in Terminal, in that folder:

   ```bash
   /bin/bash install.sh
   ```

   It does what `install.ps1` does, with these differences:

   - KiCad for macOS ships Python 3.9 without NumPy, so the installer adds NumPy 2.0.2 and, for the PowerLab router, numba 0.60 (the last releases for Python 3.9; pinned wheels with their SHA-256).
   - The KiCad MCP server and numba go to `~/Library/Application Support/PowerLabKiCadAssistant`; the plugins to `~/Documents/KiCad/10.0`.
   - GitHub CLI comes from Homebrew, if you want it.

   If you already have a clone of the library, add `--library ~/path/to/PowerLabKiCadLibraries`.

4. Sign in to Claude Code once: run `claude` in Terminal, follow the login, then type `/exit`.
5. In the **Schematic Editor**, go to **KiCad → Settings → Schematic Editor → Toolbars** and add **IPC/Scripting plugins** to the **Top main** toolbar.
6. The first time the panel saves or reloads the schematic, macOS asks whether KiCad may control your computer. Allow it (**System Settings → Privacy & Security → Accessibility**): KiCad 10 has no API for that, so the panel clicks **File → Save** and **File → Revert** itself. For that moment KiCad comes to the front, then the focus goes back.
7. The shield button in the panel's header lists what macOS allows KiCad, and so the panel and Claude: Accessibility, Automation of System Events, and the project and library folders. **Ask** brings up macOS's own question; **Open Settings** opens the right page of System Settings.

   <p align="center"><img src="docs/images/macos-permissions.png" width="60%" alt="The panel's macOS permissions sheet: Accessibility, Automation of System Events, the project folder and the library folder, each allowed"></p>

To remove it later, run `/bin/bash uninstall.sh`.

### Install on Linux

Linux support is new. It was tested with KiCad 10.0.7 on openSUSE with Python 3.13, on X11 and in a KDE Wayland session; the other distributions' package names below are untested.

1. Install KiCad 10 from your distribution or [kicad.org](https://www.kicad.org/download/linux/), start it once and quit it, so it writes its settings. The **Flatpak** KiCad isn't supported: its sandbox keeps the panel from working.
2. Install Git, Node.js 18 or newer with npm, and the system Python's packages for the panel:

   | | Window and WebView | Accessibility (saving and reloading the schematic) | Also |
   |---|---|---|---|
   | Debian, Ubuntu | `python3-wxgtk4.0 python3-wxgtk-webview4.0` | `python3-gi gir1.2-atspi-2.0 gir1.2-gtk-3.0` | `python3-venv` |
   | Fedora | `python3-wxpython4 python3-wxpython4-webview` | `python3-gobject at-spi2-core` | |
   | openSUSE | `python3-wxPython` | `python3-gobject typelib-1_0-Atspi-2_0` | |

3. `git clone https://github.com/odtu/PowerLabKiCadAssistant` anywhere, then in that folder:

   ```bash
   /bin/bash install.sh
   ```

   It does what `install.ps1` does, with these differences:

   - The Python packages go into a virtual environment of the assistant's own, in `~/.config/PowerLabKiCadAssistant` with the KiCad MCP server and numba. The system's Python is left alone. If KiCad uses another Python than `/usr/bin/python3`, pass it with `--python`.
   - The plugins go to `~/.local/share/kicad/10.0`.

   If you already have a clone of the library, add `--library ~/path/to/PowerLabKiCadLibraries`.

4. Sign in to Claude Code once: run `claude` in a terminal, follow the login, then type `/exit`.
5. In the **Schematic Editor**, go to **Preferences → Preferences → Schematic Editor → Toolbars** and add **IPC/Scripting plugins** to the **Top main** toolbar.

To remove it later, run `/bin/bash uninstall.sh`.

## Distributor searches (optional)

Out of the box, Claude looks for parts in the lab library and the LCSC/JLCPCB catalogue. New parts often reach Digi-Key, Mouser and Farnell months before LCSC, so with your own API keys Claude also checks every shortlisted part there: stock, price breaks, lifecycle (obsolete and not-for-new-designs parts are dropped) and the maker's current datasheet. Each key is free, takes about ten minutes to get, and only allows searches: no orders, no payments, nothing from your account.

| Distributor | Where to get a key | Lines for `.env` |
|---|---|---|
| Digi-Key | [developer.digikey.com](https://developer.digikey.com): sign in, create an organization, then **Production Apps → Create**. Choose only **Product Information V4**; any callback URL (e.g. `https://localhost`). A Sandbox app won't work. | `DIGIKEY_CLIENT_ID=…`<br>`DIGIKEY_CLIENT_SECRET=…` |
| Mouser | [mouser.com/api-hub](https://www.mouser.com/api-hub/): **Search API → Sign Up** (not the Cart/Order API). The currency you pick is the one prices come back in. Leave the host IP empty. | `MOUSER_API_KEY=…` |
| Farnell | [partner.element14.com](https://partner.element14.com): **Register**, then register an application with **Product Search API**, **Basic** limits. Leave the callback URL empty. | `FARNELL_API_KEY=…`<br>`FARNELL_STORE=tr.farnell.com` (optional: the store and its currency, e.g. `uk.farnell.com`) |

Put the lines in a file named `.env` in the KiCad tools' folder: `%LOCALAPPDATA%\PowerLabKiCadAssistant\KiCAD-MCP-Server\.env` on Windows, `~/Library/Application Support/PowerLabKiCadAssistant/KiCAD-MCP-Server/.env` on macOS, `~/.config/PowerLabKiCadAssistant/KiCAD-MCP-Server/.env` on Linux. Create it with Notepad if it isn't there (`.env.example` beside it shows the format). Then restart KiCad, and Claude if it runs in a terminal. You can add one, two or all three; Claude says which distributors it couldn't search.

- **Type the keys into the file yourself.** Don't paste them into the chat: the chat is stored on your computer and sent to Anthropic. Claude never writes keys into files, and the tools read them only from `.env`, never from a message.
- **The file stays on your computer.** It is ignored by git, never committed, never part of a problem report, and kept by `install.ps1 -Update` (`uninstall.ps1` deletes it with the KiCad tools' folder).
- **Use your own keys, don't share them.** Each key's daily limit (about 1000 searches at Mouser and Farnell) is shared by everyone using it, and misuse is traced to your account. Never put a key in a repository: public repositories are scanned for keys within minutes. If a key leaks, make a new one on the distributor's site and replace it in `.env`.
- Turkish distributors (Özdisan, Ekom) have no search the tools can use; Claude lists the part numbers to ask them for a quote.

## Updating

Changes are tried on the `test` branch first. When they're released to `main`, the stable branch, the panel shows a bar like *PowerLab Assistant 0.1.2 is available: …* within about 10 minutes, with **What's new** and **Update** buttons.

- **Update**, if you installed from a `git clone` of this repository: a console window pulls the new version and runs `install.ps1 -Update`. Restart KiCad when it says done.
  - `-Update` asks no questions and only replaces the panel's files. It also rebuilds the KiCad tools, but only if their pinned version or the lab's fixes to them (`patches/kicad-mcp.patch`) changed.
  - Your library, KiCad settings and GitHub setup aren't touched.
- **Update**, if you installed from a ZIP download: the release page opens in your browser. Download it and run `install.ps1 -Update`.

To be notified by e-mail as well, use **Watch → Custom → Releases** on this repository.

## Use

Click the **PowerLab Assistant** button on the toolbar of the PCB Editor or the Schematic Editor. Type a short request and press Enter. For example:

- *Create a symbol and footprint library for the LMR38020*
- *Run DRC and summarize the violations*
- *What is this part connected to?* (select it first)
- *Render the top side and show it to me*

The panel shows each step Claude takes, plus any images it renders.

- **Tabs:** the block plan, the design review and other documents of a chat open in tabs next to it, so you can look at them and write to Claude at the same time. The design review has a button for each part: summary, what needs you, each severity of the open findings (Critical to Cosmetic), what was fixed, and the views. The button at the end of the tabs opens the one you're looking at in a bigger window.
- **Beside KiCad's window (Windows):** the panel sits at the right edge of the editor you work in, follows it when you move, resize or minimize it, and comes to the front with it. A maximized editor gets narrower to make room; closing the panel gives it its size back. Drag the panel's left edge to change its width. To have it float as a window of its own, drag it away by its title or press the panel button in the header; the button attaches it again.
- **Models:** the model picker under the input box switches between Claude models. Each entry runs the newest model of its family that your Claude Code and plan offer. The default is **Opus at high effort**: Opus 5.6 from Claude Code 2.1.354 on (the panel's Update button updates an older one). To change the effort, set `"effort"` (`low`, `medium`, `high`, `xhigh` or `max`) in `%APPDATA%\PowerLabKiCadAssistant\settings.json`.
- **Languages:** the language picker beside it sets the panel's language and the language Claude replies in: English, Türkçe, 简体中文, 繁體中文, Deutsch, Français, Español, Português (Brasil), Italiano, Polski, Русский, Українська, العربية, فارسی, हिन्दी, 日本語, 한국어, Tiếng Việt and Bahasa Indonesia. It starts in Windows' display language (English if that isn't one of them). The translations are machine-made; corrections are welcome as issues or pull requests to `plugin/powerlab_assistant/lang/`.
- **Continuing a chat:** the chat is kept per project. When you come back to it later, Claude gets your last three prompts and looks at the project again, instead of reading the whole earlier conversation, which saves a lot of tokens. It reads the earlier chat only if it can't tell how to continue. The same happens once a chat gets very long.
- **Attachments:** attach screenshots, datasheets (PDF) or other files with the 📎 button, or paste or drop them into the input box. Pasted and dropped files are kept for a week in `%TEMP%\PowerLabAssistant\attachments`.
- **Usage:** the corner under the input box shows how much of your Claude plan's limit is used (e.g. *5h 49%*) and how full this chat's context is. Hover for the reset time. Start a new chat (**+**) when the context gets full.
- **One panel for both editors:** the button in the PCB Editor and the one in the Schematic Editor show or hide the same panel, with one chat per project. Ask about either side from wherever you are: Claude sees the board and the schematic, which editor you're working in, and what is selected in each. The panel also follows you into the **Symbol Editor** and **Footprint Editor**: Claude sees which symbol or footprint you have open, its library file, and whether it has unsaved changes. KiCad 10 has no room for plugin buttons in those two editors, so open the panel from the PCB or Schematic Editor and leave it open.
- **One panel per KiCad:** with two KiCad windows open (two projects), each one's button opens a panel of its own, titled with its project, and Claude works only on that KiCad. KiCad 10 on Windows gives an API connection only to the first KiCad, so the panel leaves an empty `%TEMP%\kicad\api.sock` file that makes every KiCad started afterwards open its own. If a panel says to restart its KiCad, that KiCad was started before the file existed: save, close it and start it again.
- **Chats are kept:** closing the panel, the editor or KiCad doesn't lose the chat. Reopen the panel on the same project and it continues where you left off. **+** starts a new chat.

**Board:**

- Some board edits (move, rotate, delete and others) apply live through KiCad's API server.
- When Claude changes the board file instead, the panel tells you to use **File → Revert**.

**Schematic:**

- Before each message, the panel makes sure the schematic is saved.
- After Claude changes a sheet, the panel reloads it in the Schematic Editor for you.

## Skills

Skills teach Claude how the lab does specific jobs. The installer copies them to your Claude skills folder (`%USERPROFILE%\.claude\skills\powerlab-*`). Claude uses one automatically when your request matches it, both in the panel and in a terminal session started from the panel.

| Skill | What it does | Try |
|---|---|---|
| `powerlab-board-requirements` | Before a new board is started, Claude asks for its requirements in a few short rounds of answer buttons (every question also has **Other…**, a box for your own answer): what it does, size, layers and layout, working temperature, cost and quantity, mounting and mechanics, and, if you need them, special conditions like altitude, EMI/EMC targets, humidity, vibration or a safety standard. You can attach a hand sketch, an enclosure drawing or a block diagram, add notes in your own words, or answer "use the lab defaults". The answers go into `design-requirements.md` in your project, with what they mean for the design (clearances, layers, part ratings, outline), and Claude keeps to them in later steps. | *Start a new board from scratch* |
| `powerlab-pcb-design-rules` | The lab's [PCB design rules](https://github.com/odtu/Powerlab/blob/master/KiCAD/PCB_DESIGN_RULES.md) (without the lab's drawing sheet, logo and QR code: boards get a small "Designed with PowerLab KiCad Assistant and Claude" silkscreen text instead). It covers the PCBWay standard-price spec, DRC constraints, net classes, schematic rules, and placement, routing, via and pour rules. It also carries a **review handbook** of 233 layout rules, collected from manufacturer application notes, fab capability pages and expert reviews of real boards, each with a severity, what it looks like on a board, the fix and its sources. Claude follows it for any schematic or PCB design work. | *Set up the design rules for this board* |
| `powerlab-placement` | Before placing any part, Claude shows a block plan in the panel: the board, in its real shape from Edge.Cuts (round, rectangular or any other), with each functional block where it would go, top side solid and bottom side hatched, and how long the important connections will be. Board texts (board info, company text) and logos are on the plan too, so you can place them the same way. Hover a block to light it up; click it and KiCad selects its parts in the PCB editor and the schematic. Drag blocks to where you want them (the important connections, like the gate lines, follow and show the gap as you drag), turn a block (90° and 45° buttons, or type any angle), or move one to the other side with **Move to bottom side** / **Move to top side**, then press **Send moves to Claude**: Claude checks your plan and updates it. Gate drive and hot loops get the shortest distances: the gate driver sits in the middle of the MOSFETs it drives, and the MCU moves to the free space near it. It shows you the plan and asks whether to move anything; only then does it place the parts, block by block, and run the design review. | *Do the placement* |
| `powerlab-visual-review` | Claude renders the board (2D layer views in colour, plus 3D) after every placement or routing step. It looks at each view against the design rules, fixes what it sees, and shows you the views in the panel. Renders go to `%TEMP%\PowerLabAssistant\views` and are cleaned after a week. | *Show me the routing* |
| `powerlab-design-review` | When Claude finishes placing or routing a board, it reviews its own work: DRC (zones refilled, every track error, schematic parity), rendered views, the lab rules and the review handbook. It fixes what it can on its own, checks again, and repeats until nothing it can fix is left (at most 5 rounds). What needs your decision or information (a connector to move, a current it doesn't know, a track only you can delete in KiCad) goes on a *Needs you* list. The final review shows in the panel: the verdict, open findings by severity, what was fixed, and the board views. Click any place in it (marked ⌖) and KiCad selects those parts or that net in the PCB editor and zooms there; the schematic editor follows, on the right sheet. It is also saved as `design-review\design-review.pdf` in your project (**Open PDF**). | *Review the board* |
| `powerlab-autoroute` | Routes the board with the PowerLab router (from a routing plan you agree) or by hand, in KiCad. Claude first sets the lab design rules and net classes (power tracks sized for their current) and keeps hand-routed, locked copper. Then it routes power and gate drive first, with short hot loops and gate loops; then the rest, with 45° tracks, pads entered at their centres, few corners and vias, and copper pours round power rails; GND pours kept whole, with thermal reliefs; and GND stitching vias at the end. It finishes what the router leaves by hand (small part moves of up to 2 mm or 90° turns are listed in the review), checks the tracks with `check_routing` and DRC, fixes what they find, and runs the design review without asking. | *Route the board* |
| `powerlab-datasheet-lookup` | Answers questions about parts from the manufacturer's datasheet, never from memory: ratings, pinouts, electrical characteristics, values read off graphs, application circuits, package drawings. Each value comes with its conditions and the datasheet page it's on, and Claude shows you the table or graph it read. Datasheets are kept in `Documents\PowerLab Datasheets` for all your projects (`datasheet_dir` in `config.json` moves it). Some makers (ST, Nexperia) only let a person download their PDFs. Claude then takes LCSC's copy of the datasheet, with nothing for you to do, and tells you its date: LCSC's copy can be an older revision than the maker's. When the newest revision matters, or LCSC doesn't stock the part, Claude opens the maker's page in your browser; you download or save the PDF to your Downloads folder, and Claude takes it from there. You can also attach a datasheet to the chat. | *What's the max VGS of IPB017N10N5?* |
| `powerlab-component-research` | Finds and compares parts for a need: it turns the need into hard requirements (with the margins from your requirements, or says which it assumed), looks in the METU Power Lab library first, then searches the LCSC/JLCPCB catalogue by parameters or words (stock and price included) and, with your [API keys](#distributor-searches-optional), Digi-Key, Mouser and Farnell for stock, price and lifecycle, checks every shortlisted part in its datasheet, and recommends one with a runner-up in a comparison table that cites a datasheet page in each cell. A part the lab library doesn't have yet can be made from its datasheet and shared with **Share**. | *Find a 100 V MOSFET for the 48 V half-bridge, about 30 A* |

Routed power-electronics boards always need a human review: loop areas, return paths, and track widths on high-current nets.

## The METU Power Lab library

The panel keeps your library clone up to date. When new parts are merged on GitHub, a bar offers **Update**.

![Some of the lab's parts: gate driver, MOSFET, GaN power stage, buck converter, current sense amplifier and magnetic encoder symbols, with footprints below them](docs/images/libraries.png)

Claude creates library parts in your clone, following [`HowToCreateNewDesign/DesignRules.md`](https://github.com/odtu/PowerLabKiCadLibraries/blob/main/HowToCreateNewDesign/DesignRules.md). When you have new or changed parts, the bar offers **Share**. Share:

1. Runs the lab's standards check on your changes. It compares each new or changed footprint with the pad positions Claude read from the maker's drawing (`footprints/datasheet_checks/`); a footprint without that entry can't be shared. Symbols with named pins are compared the same way with the maker's pin table (`symbols/datasheet_checks/`).
2. Shows exactly which library files will be sent.
3. Opens a pull request from your GitHub account.

The same checks run on the pull request. For lab members (write access), it **merges automatically once they pass**, and everyone gets the parts with the next **Update**. Pull requests from others wait for a maintainer.

The checks can't confirm that the drawing and the pin table were read correctly, so look at those before you share. On GitHub, the `hold` label keeps a pull request open for review. Only files under `symbols/`, `footprints/` and `3dmodels/` are ever shared.

## Reporting problems

Use the **bug button** in the panel header, or **Report** on an error message. You'll see the full report before anything is sent:

- **GitHub connected (recommended):** **Submit** files the issue with your account, and you get notified about the fix. The panel can set up the connection for you (**Connect GitHub**).
- **Not connected:** **Open in browser** opens a pre-filled form here. Check it and press *Submit new issue*.

Reports are public, so don't add confidential details to the description.

## Known limitations

- **KiCad 10's schematic API is limited.** It can't report the selection, save or reload. The panel works around this by using the editor's own **Edit → Copy**, **File → Save** and **File → Revert**. Your clipboard is restored afterwards. On Windows this needs KiCad's menus in **English**; on macOS and Linux any language KiCad ships works (the panel reads KiCad's own translations).
- **On macOS and Linux the schematic selection is what you copy.** Driving **Edit → Copy** would pull KiCad to the front with every message on macOS, and doesn't work on Wayland, so there the panel uses what you last copied with **⌘C** or **Ctrl+C** in the schematic editor. The PCB editor's selection comes from KiCad's API, as on Windows.
- **Claude's permissions are limited.** Inside the panel, Claude can only use the KiCad tools, read and write files, search the web, run `kicad-cli`, and zip outputs with `tar -a -cf`. Other shell commands are blocked, because the panel can't ask you for permission mid-run. Use the terminal button to continue a conversation in a full Claude Code session.
- **The KiCad tools get small fixes from this repository.** `patches/kicad-mcp.patch` keeps 3D models when parts are rotated (kipy 0.8 drops them), and adds the PowerLab router. The installer applies it on top of the pinned KiCad MCP server.
- **On Wayland no program can raise another one's window or stay above it.** The panel's pin and its jump to the PCB editor may do nothing there.
- **KiCad 10 only.** macOS and especially Linux support are newer: please report what doesn't work.

## Contributing

Bug reports, pull requests, translations and testing are welcome. Open pull requests against the `test` branch: `main` only changes when a tested version is released. [CONTRIBUTING.md](CONTRIBUTING.md) explains the setup, the tests, where the code is and the project's rules. [CONTRIBUTORS.md](CONTRIBUTORS.md) lists the people who have helped.

## License

[CERN Open Hardware Licence Version 2 - Strongly Reciprocal](LICENSE), like the METU Power Lab libraries.

Claude and Claude Code are products of Anthropic. This project is not affiliated with or endorsed by Anthropic.

It builds on other open-source projects, which keep their own licenses:
- **KiCad tools:** KiCAD-MCP-Server (MIT), with a small MIT-licensed patch from this repository.
- **Board views:** PyMuPDF (AGPL-3.0).
- **KiCad** itself (GPL-3.0).

The installer downloads these from their official sources; this repository doesn't redistribute them. The full list, with links and licenses, is in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
