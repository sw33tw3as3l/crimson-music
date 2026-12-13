#!/usr/bin/env python3
"""Super+M drop-down toggle for Crimson Music."""
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from hypr_ctl import toggle_dropdown

if __name__ == "__main__":
    print(toggle_dropdown())
