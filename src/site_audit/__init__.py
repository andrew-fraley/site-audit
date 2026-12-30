"""site-audit: deterministic, polite audits of small-business websites."""

from importlib.metadata import version

# Read from the installed package metadata so pyproject.toml stays the one source.
__version__ = version("site-audit")
