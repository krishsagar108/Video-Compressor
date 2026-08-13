#!/usr/bin/env python3
"""
Lecture Compressor
==================

Entry point. Run this file to launch the application:

    python main.py

See README.md for installation instructions (including FFmpeg, which is
required and is NOT installed automatically by pip).
"""

import sys
import traceback


def _fatal_startup_error(message: str) -> None:
    """
    If something goes wrong before the GUI can even open (e.g. a missing
    Python dependency), print a clear message to the console AND try to
    show a native message box, since the user may have double-clicked
    this file and won't see a terminal.
    """
    print("=" * 70)
    print("Lecture Compressor failed to start")
    print("=" * 70)
    print(message)
    print("=" * 70)
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Lecture Compressor - Startup Error", message)
        root.destroy()
    except Exception:
        pass  # console output above is the fallback


def main() -> int:
    missing = []
    try:
        import customtkinter  # noqa: F401
    except ImportError:
        missing.append("customtkinter")

    if missing:
        _fatal_startup_error(
            "Missing required Python package(s): " + ", ".join(missing) + "\n\n"
            "Install dependencies first with:\n"
            "    pip install -r requirements.txt\n\n"
            "See README.md for full setup instructions."
        )
        return 1

    try:
        from app.gui import run_app
        run_app()
    except Exception as e:  # noqa: BLE001
        _fatal_startup_error(f"Unexpected error: {e}\n\n{traceback.format_exc()}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
