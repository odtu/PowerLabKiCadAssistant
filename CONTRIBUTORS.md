# Contributors

Thank you to everyone who has helped build PowerLab KiCad Assistant.

## Maintainer

- **Ekrem Turan Fırat** ([@ekremturanfirat](https://github.com/ekremturanfirat)), METU Power Lab: created and maintains the assistant.

## Code

- **Selçuk DİNÇ** ([@selcukdinc](https://github.com/selcukdinc)): macOS support, with `install.sh`, the panel on macOS and KiCad's menus in any language ([#112](https://github.com/odtu/PowerLabKiCadAssistant/pull/112)); a faster panel on macOS and the permissions sheet ([#113](https://github.com/odtu/PowerLabKiCadAssistant/pull/113)); KiCad MCP fixes for sheet page numbers, global library tables and saved-board tools in live sessions ([#115](https://github.com/odtu/PowerLabKiCadAssistant/pull/115)); telling Claude how to save tokens ([#116](https://github.com/odtu/PowerLabKiCadAssistant/pull/116)); past conversations as transcripts that cost no tokens ([#117](https://github.com/odtu/PowerLabKiCadAssistant/pull/117)); the model picker with effort per model, the pin for floating, no false "Board changed" and the Dock icon ([#118](https://github.com/odtu/PowerLabKiCadAssistant/pull/118)); the design-rules skill split into parts ([#120](https://github.com/odtu/PowerLabKiCadAssistant/pull/120)).
- **aaronw2** ([@aaronw2](https://github.com/aaronw2)): Linux support, with window control through AT-SPI, `install.sh` and `uninstall.sh` on Linux and the KiCad and XDG paths ([#126](https://github.com/odtu/PowerLabKiCadAssistant/pull/126)).
- **Matthias** ([@ma-t-thias](https://github.com/ma-t-thias)): `install.ps1` working with Claude Code installed from npm ([#129](https://github.com/odtu/PowerLabKiCadAssistant/pull/129)).

## Problem reports

Everyone who has sent a problem report from the panel. Most fixes started with one of them.

- **BennyWong228** ([@BennyWong228](https://github.com/BennyWong228)): [#123](https://github.com/odtu/PowerLabKiCadAssistant/issues/123)
- **ryanme321** ([@ryanme321](https://github.com/ryanme321)): [#124](https://github.com/odtu/PowerLabKiCadAssistant/issues/124)
- **aaronw2** ([@aaronw2](https://github.com/aaronw2)): [#128](https://github.com/odtu/PowerLabKiCadAssistant/issues/128)
- **Smetronic** ([@smetronic](https://github.com/smetronic)): [#131](https://github.com/odtu/PowerLabKiCadAssistant/issues/131)

## Built on

- [KiCAD-MCP-Server](https://github.com/mixelpixx/KiCAD-MCP-Server) by mixelpixx (MIT License): the KiCad tools Claude uses. The lab's fixes to it are in `patches/kicad-mcp.patch`.
- METU Power Lab's [PCB design rules](https://github.com/odtu/Powerlab/blob/master/KiCAD/PCB_DESIGN_RULES.md) and the review handbook from [odtu/PCBDesignWClaude](https://github.com/odtu/PCBDesignWClaude): the design-rules skill.
- [Claude](https://www.anthropic.com/claude) and [Claude Code](https://docs.claude.com/claude-code) by Anthropic: co-author of most commits, and the auto-fix workflow that turns problem reports into pull requests.

The full list of outside software and its licenses is in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Adding yourself

When your first pull request is merged, add yourself under **Code** (in that pull request or a later one), or a maintainer will add you. One line: your name, your GitHub link and what you contributed. Translations, testing and documentation count too: add a heading for them when the first one arrives.
