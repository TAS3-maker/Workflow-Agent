"""Voice-controlled smart workflow assistant entry point."""

import ctypes
import sys

# Set process DPI awareness before importing audio/desktop-control packages.
# On scaled Windows displays, a thread-only setting still left layered-window
# coordinates virtualized when UpdateLayeredWindow composed the border.
if sys.platform == "win32":
    user32 = ctypes.windll.user32
    try:
        set_dpi_context = user32.SetProcessDpiAwarenessContext
        set_dpi_context.argtypes = [ctypes.c_void_p]
        set_dpi_context.restype = ctypes.c_bool
        if not set_dpi_context(ctypes.c_void_p(-4)):
            user32.SetProcessDPIAware()
    except AttributeError:
        user32.SetProcessDPIAware()

from assistant.config import Settings
from assistant.service import Assistant


def main() -> None:
    settings = Settings.from_env()
    Assistant(settings).run()


if __name__ == "__main__":
    main()
