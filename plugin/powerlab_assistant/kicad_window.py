"""Drive the KiCad editor windows, the clipboard and KiCad's processes, for this platform.

KiCad 10's schematic editor exposes no save/revert/selection over the IPC API and doesn't
watch its files, so the panel uses the editor's own File > Save, File > Revert and Edit > Copy
menu commands instead: through the native Windows menu (kicad_window_win), macOS accessibility
(kicad_window_mac) or Linux's AT-SPI (kicad_window_linux). The modules have the same functions.
"""

import sys

if sys.platform == "win32":
    from .kicad_window_win import *  # noqa: F401,F403
    from . import kicad_window_win as platform_module
    from .kicad_window_win import KICAD_EXES  # noqa: F401
elif sys.platform == "darwin":
    from .kicad_window_mac import *  # noqa: F401,F403
    from . import kicad_window_mac as platform_module
    from .kicad_window_mac import KICAD_EXES  # noqa: F401
else:
    from .kicad_window_linux import *  # noqa: F401,F403
    from . import kicad_window_linux as platform_module
    from .kicad_window_linux import KICAD_EXES  # noqa: F401


def window_access_error():
    """Why the editor windows can't be driven, "" when they can. Read from the platform's
    module: `import *` copied its access_error once, at import."""
    return getattr(platform_module, "access_error", "")
