# Third-party software

The PowerLab KiCad Assistant's own code is licensed under CERN-OHL-S-2.0 (see [LICENSE](LICENSE)). It builds on the projects below, which keep their own licenses. Licenses were checked on 2026-10-08 against each project's license file or package metadata.

## Included in this repository

| What | Where | From | License |
|---|---|---|---|
| Changes to KiCAD-MCP-Server | `patches/kicad-mcp.patch` | Changes code from [mixelpixx/KiCAD-MCP-Server](https://github.com/mixelpixx/KiCAD-MCP-Server), © 2024 mixelpixx | MIT, the same license as the code it changes. The notice is at the top of the patch. |

## Downloaded by `install.ps1`

The installer downloads these from their official sources into `%LOCALAPPDATA%\PowerLabKiCadAssistant` (or into KiCad's Python). This repository doesn't contain or redistribute them, and nothing is modified except the KiCAD-MCP-Server patch above.

| Software | Used for | License |
|---|---|---|
| [KiCAD-MCP-Server](https://github.com/mixelpixx/KiCAD-MCP-Server) (pinned commit, see `install.ps1`) | KiCad tools for Claude | MIT |
| …its npm dependencies (94 packages, e.g. [MCP TypeScript SDK](https://github.com/modelcontextprotocol/typescript-sdk), [zod](https://github.com/colinhacks/zod), [express](https://github.com/expressjs/express)) | | MIT, ISC, BSD-2-Clause, BSD-3-Clause. The MCP SDK is moving from MIT to Apache-2.0. |
| …its Python dependencies, installed into KiCad's Python | | |
| [kicad-python (kipy)](https://pypi.org/project/kicad-python/) | KiCad IPC API | MIT |
| [sexpdata](https://pypi.org/project/sexpdata/) | | BSD-2-Clause |
| [kicad-skip](https://pypi.org/project/kicad-skip/) | | LGPL-2.0-or-later |
| [Pillow](https://pypi.org/project/pillow/) | | MIT-CMU |
| [PyMuPDF](https://pypi.org/project/PyMuPDF/) | rendering board views; reading datasheets (`fetch_datasheet`, `read_datasheet`) | **AGPL-3.0** or an Artifex commercial license |
| [CairoSVG](https://pypi.org/project/CairoSVG/) | | LGPL-3.0-or-later |
| [colorlog](https://pypi.org/project/colorlog/), [pydantic](https://pypi.org/project/pydantic/) | | MIT |
| [requests](https://pypi.org/project/requests/) | | Apache-2.0 |
| [python-dotenv](https://pypi.org/project/python-dotenv/) | | BSD-3-Clause |
| [numba](https://pypi.org/project/numba/) 0.68.0 (pinned wheel and SHA-256, see `install.ps1`), into `%LOCALAPPDATA%\PowerLabKiCadAssistant\pylib`, not KiCad's Python | PowerLab router's compiled search | BSD-2-Clause; code it contains from other projects (CPython, NumPy, NetworkX, cloudpickle, …) is listed with its licenses (PSF-2.0, BSD, MIT) in the wheel's `LICENSES.third-party` |
| [llvmlite](https://pypi.org/project/llvmlite/) 0.50.0 (numba's compiler backend, same folder) | | BSD-2-Clause; the LLVM it bundles: Apache-2.0 WITH LLVM-exception (the wheel's `LICENSE.thirdparty`); the wheel also carries Microsoft's Visual C++ runtime (`msvcp140.dll`), under Microsoft's redistributable terms |
| macOS (`install.sh`): [numba](https://pypi.org/project/numba/) 0.60.0 and [llvmlite](https://pypi.org/project/llvmlite/) 0.43.0 instead, the last releases for KiCad for macOS's Python 3.9 (pinned cp39 wheels and SHA-256 for arm64 and x86_64, see `install.sh`), into `~/Library/Application Support/PowerLabKiCadAssistant/pylib` | PowerLab router's compiled search | BSD-2-Clause, with the same third-party files in the wheels as above (no Visual C++ runtime) |
| macOS (`install.sh`): [NumPy](https://numpy.org/) 2.0.2 (pinned cp39 wheel and SHA-256), into KiCad's Python user folder: KiCad for macOS doesn't ship NumPy | PowerLab router, KiCad MCP server | BSD-3-Clause; it bundles OpenBLAS and LAPACK (BSD-3-Clause), the GCC runtime (GPL-3.0 WITH GCC-exception-3.1) and libquadmath (LGPL-2.1-or-later), listed in the wheel's `LICENSE.txt` |
| Linux (`install.sh`): numba 0.68.0 and llvmlite 0.50.0 as on Windows (PyPI's manylinux wheels, pinned with their SHA-256 in `tools/pylib-linux.txt`), into `~/.config/PowerLabKiCadAssistant/pylib`; the Python packages above go into `~/.config/PowerLabKiCadAssistant/venv` | PowerLab router's compiled search | As above (no Visual C++ runtime) |

## Installed by you

| Software | License |
|---|---|
| [KiCad 10](https://www.kicad.org/) (the panel runs inside it and uses its Python, `pcbnew` and the bundled wxPython and, on Windows, [NumPy](https://numpy.org/); the PowerLab router uses NumPy) | GPL-3.0; wxPython: wxWindows Library Licence; NumPy: BSD-3-Clause |
| [Claude Code](https://docs.claude.com/claude-code) | Anthropic proprietary; used under your own Claude account and Anthropic's terms |
| [Node.js](https://nodejs.org/), [Git](https://git-scm.com/), [GitHub CLI](https://cli.github.com/) (optional) | MIT; GPL-2.0 (Git); MIT |
| Linux: [PyGObject](https://pygobject.gnome.org/), [at-spi2-core](https://gitlab.gnome.org/GNOME/at-spi2-core) (AT-SPI) and GTK 3, from your distribution: how the panel clicks File > Save and File > Revert in the schematic editor. Optional: [wmctrl](https://packages.debian.org/stable/wmctrl), to raise KiCad's window on X11 | LGPL-2.1-or-later; wmctrl: GPL-2.0-or-later |
| macOS and Linux: a Chromium browser for review PDFs ([Google Chrome](https://www.google.com/chrome/), [Microsoft Edge](https://www.microsoft.com/edge), Chromium or Brave), used headless if one is installed | Proprietary (Chrome, Edge); MPL-2.0 (Brave); BSD-3-Clause (Chromium) |

## Web services the tools use

Nothing is downloaded or redistributed from these; the kicad tools send them requests and use the answers.

| Service | Used for | Terms |
|---|---|---|
| [jlcsearch](https://jlcsearch.tscircuit.com) by [tscircuit](https://github.com/tscircuit/jlcsearch) | `search_lcsc_catalog`: parts, stock and prices from the LCSC/JLCPCB catalogue | Free public service; its code is MIT. Catalogue data is LCSC's |
| [Digi-Key Product Information API](https://developer.digikey.com) | `digikey_search_parts`: stock, prices, lifecycle and parameters | Digi-Key's API terms, under the user's own API app; only with the user's keys |
| [Mouser Search API](https://www.mouser.com/api-search/) | `mouser_search_parts`: stock, prices, lifecycle and parameters | Mouser's API terms, under the user's own key; only with that key |
| [element14 Product Search API](https://partner.element14.com) (Farnell) | `farnell_search_parts`: stock, prices, status and parameters | element14's API terms, under the user's own key; only with that key |
| [LCSC](https://www.lcsc.com) product pages and datasheet files | `fetch_datasheet`: LCSC's copy of a datasheet when the maker refuses programs | LCSC's site terms; datasheets stay their makers' copyright and are kept only in the user's own library |
| Part makers' sites (TI, onsemi, …) | `fetch_datasheet`: datasheet PDFs | Each maker's site terms and copyright |

## Used by this repository's GitHub workflows

| Action | License |
|---|---|
| [actions/checkout](https://github.com/actions/checkout), [actions/setup-python](https://github.com/actions/setup-python), [actions/upload-artifact](https://github.com/actions/upload-artifact), [actions/github-script](https://github.com/actions/github-script) | MIT |
| [anthropics/claude-code-action](https://github.com/anthropics/claude-code-action) | MIT |
| [NumPy](https://numpy.org/) and [Pillow](https://pypi.org/project/pillow/), installed on the runners for the tests (the versions KiCad 10 ships) | BSD-3-Clause; MIT-CMU |
| [KiCAD-MCP-Server](https://github.com/mixelpixx/KiCAD-MCP-Server) at the pinned commit, checked out by the auto-fix workflow so Claude can fix it | MIT |

When you add a dependency, add it here with its license.
