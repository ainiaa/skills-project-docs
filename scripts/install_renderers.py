#!/usr/bin/env python3
"""Delegate renderer management to the installed Diagram Skill."""

import os
import sys

from diagram_dependency import installed_runtime


if __name__ == "__main__":
    try:
        installer = installed_runtime() / "install_renderers.py"
        os.execv(sys.executable, [sys.executable, str(installer), *sys.argv[1:]])
    except (OSError, ValueError) as error:
        sys.exit(str(error))
