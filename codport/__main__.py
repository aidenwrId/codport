"""
Entry point.

`python -m codport` with no arguments opens the desktop interface; with
arguments it behaves as the CLI. The frozen executable uses the same rule, so
double-clicking the .exe gives you the GUI and running it from a terminal gives
you the command line.
"""

import sys

from codport.cli import main

if __name__ == "__main__":
    if len(sys.argv) == 1:
        from codport.gui.app import run_gui

        sys.exit(run_gui())
    sys.exit(main())
