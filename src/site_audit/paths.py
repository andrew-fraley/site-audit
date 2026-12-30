"""Where site-audit keeps its files.

Paths are measured from the project folder, not from the folder the command is
typed in. Set SITE_AUDIT_HOME to keep settings, data and output elsewhere.
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HOME = Path(os.environ.get("SITE_AUDIT_HOME") or PROJECT_ROOT).expanduser().resolve()

ENV_FILE = HOME / ".env"
CONFIG_DIR = HOME / "config"
DATA_DIR = HOME / "data"
DB_PATH = DATA_DIR / "site_audit.db"
OUTPUT_DIR = HOME / "output"
