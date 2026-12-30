"""Small pieces shared by the CLI modules."""

import typer

from site_audit import paths
from site_audit.config import ConfigError, load_config

# Config and .env are read from the folder you run `site-audit` in (the repo root).


def warn_placeholder_contact() -> None:
    # G2: a placeholder contact warns instead of blocking.
    try:
        if load_config(paths.CONFIG_DIR).http.has_placeholder_contact:
            typer.echo("Warning: http.user_agent still has a placeholder contact.", err=True)
    except ConfigError:
        pass  # the command itself reports config problems
