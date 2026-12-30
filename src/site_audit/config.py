"""Load and validate config/site-audit.yaml and the plain-text domain lists (SPEC 4.5, 15).

Every model forbids unknown keys, so a typo like `min_delay_second` fails loudly
instead of silently falling back to a default. Every loader takes its folder as a
required argument: only the CLI decides where the real files live, so a test can
never reach them by forgetting an argument.
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError

CONFIG_FILE = "site-audit.yaml"
DIRECTORY_LIST = "directory_domains.txt"
SKIP_LIST = "skip_domains.txt"
# Optional, git-ignored: your own local skip entries, kept out of the public repo.
SKIP_LIST_LOCAL = "skip_domains.local.txt"


class ConfigError(Exception):
    """A config file is missing, unreadable, or invalid. The message says which and why."""


class StrictModel(BaseModel):
    """Base model: reject unknown keys."""

    model_config = ConfigDict(extra="forbid")


class HttpConfig(StrictModel):
    user_agent: str
    # Politeness floor: going under 2 s is not a config edit; it needs a deliberate code change.
    min_delay_seconds: float = Field(ge=2.0)
    connect_timeout: float = Field(gt=0)
    read_timeout: float = Field(gt=0)
    max_redirects: int = Field(ge=0)
    max_body_bytes: int = Field(gt=0)

    @property
    def has_placeholder_contact(self) -> bool:
        """True until the owner sets a real contact; the CLI warns instead of refusing."""
        return "CHANGE_ME" in self.user_agent


class CacheConfig(StrictModel):
    dir: Path
    ttl_days: int = Field(ge=0)


class InputConfig(StrictModel):
    """Default CSV column names; CLI flags override them."""

    url_column: str
    name_column: str
    id_column: str
    phone_column: str


class LinksConfig(StrictModel):
    max_internal: int = Field(ge=0)
    max_external: int = Field(ge=0)


class PsiConfig(StrictModel):
    timeout: float = Field(gt=0)


class ScoringConfig(StrictModel):
    severity_points: dict[Literal["critical", "major", "minor", "info"], int]


class SummaryConfig(StrictModel):
    max_findings: int = Field(ge=1)
    min_confidence: Literal["high", "medium", "low"]


class ReportConfig(StrictModel):
    business_name: str
    sender_name: str
    contact_line: str


class Config(StrictModel):
    """config/site-audit.yaml (SPEC 15)."""

    http: HttpConfig
    cache: CacheConfig
    input: InputConfig
    links: LinksConfig
    psi: PsiConfig
    scoring: ScoringConfig
    summary: SummaryConfig
    report: ReportConfig


def load_config(config_dir: Path) -> Config:
    """Read and validate <config_dir>/site-audit.yaml."""
    path = config_dir / CONFIG_FILE
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"Config file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} is empty or not a mapping")
    try:
        return Config.model_validate(data)
    except ValidationError as exc:
        # Report every problem at once so the file can be fixed in one pass.
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise ConfigError(f"{path} is invalid: {problems}") from exc


def load_domain_list(path: Path) -> list[str]:
    """Read a one-entry-per-line list, ignoring blank lines and `#` comments."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"Domain list not found: {path}") from exc
    entries = []
    for line in text.splitlines():
        entry = line.split("#", 1)[0].strip().lower()
        if entry:
            entries.append(entry)
    return entries


def load_skip_list(config_dir: Path) -> list[str]:
    """The committed skip list plus the optional local one, if it exists."""
    entries = load_domain_list(config_dir / SKIP_LIST)
    local = config_dir / SKIP_LIST_LOCAL
    if local.exists():
        entries += load_domain_list(local)
    return entries


@dataclass(frozen=True)
class Settings:
    """Secrets from .env (SPEC 15). Blank until the feature that needs them is used."""

    psi_api_key: str


def load_settings(env_file: Path) -> Settings:
    """Read env_file (usually .env); a real environment variable wins over the file.

    Only the CLI calls this with the real .env; tests run in a temp folder.
    """
    load_dotenv(env_file)  # copies KEY=value lines into os.environ, never overwriting
    return Settings(psi_api_key=os.getenv("PSI_API_KEY", "").strip())
