"""Configuration locale du pilote Après, indépendante de Sellbird."""

import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent
PRIVATE_DIR = ROOT / "data" / "sav"
SHOP_DOMAIN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.myshopify\.com")
SLACK_URL = re.compile(r"https://hooks\.slack\.com/services/[\w-]+/[\w-]+/[\w-]+", re.ASCII)


class ConfigError(ValueError):
    """Erreur affichable : ne jamais y inclure les valeurs des secrets."""


def normalize_tag(tag: str) -> str:
    # Comparaison par tag entier, insensible à la casse et aux accents.
    text = unicodedata.normalize("NFD", tag.strip().casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


@dataclass(frozen=True)
class Settings:
    mode: str = "demo"
    shop_domain: str = ""
    access_token: str = field(default="", repr=False)
    lookback_days: int = 60
    unfulfilled_hours: int = 48
    missing_tracking_hours: int = 72
    stalled_tracking_hours: int = 72
    open_return_days: int = 5
    excluded_tags: frozenset[str] = frozenset({"precommande", "preorder"})
    slack_webhook_url: str = field(default="", repr=False)
    tickets_csv_path: Path | None = None

    def __post_init__(self) -> None:
        if self.mode not in {"demo", "live"}:
            raise ConfigError("MODE doit valoir demo ou live.")
        if not 1 <= self.lookback_days <= 60:
            raise ConfigError("LOOKBACK_DAYS doit être compris entre 1 et 60.")
        thresholds = (
            self.unfulfilled_hours,
            self.missing_tracking_hours,
            self.stalled_tracking_hours,
            self.open_return_days,
        )
        if min(thresholds) < 1:
            raise ConfigError("Les seuils doivent être strictement positifs.")
        if self.mode == "live":
            if not SHOP_DOMAIN.fullmatch(self.shop_domain):
                raise ConfigError("SHOPIFY_SHOP_DOMAIN : nom d’hôte .myshopify.com requis.")
            if not re.fullmatch(r"[!-~]+", self.access_token):
                raise ConfigError("SHOPIFY_ACCESS_TOKEN absent ou invalide.")
            if self.slack_webhook_url and not SLACK_URL.fullmatch(self.slack_webhook_url):
                raise ConfigError("SLACK_WEBHOOK_URL : webhook Slack HTTPS invalide.")
            if self.slack_webhook_url and self.tickets_csv_path:
                raise ConfigError("Choisir le CSV de tickets ou Slack, pas les deux (devis § 02).")


def load_config(mode: str | None = None, env_file: Path = ROOT / ".env") -> Settings:
    """Priorité : argument CLI, environnement du processus, fichier .env, défauts."""
    env = {**dotenv_values(env_file, encoding="utf-8-sig", interpolate=False), **os.environ}

    def value(key: str, default: str = "") -> str:
        return (env.get(key) or "").strip() if key in env else default

    def number(key: str, default: int) -> int:
        try:
            return int(value(key, str(default)))
        except ValueError:
            raise ConfigError(f"{key} doit être un entier.") from None

    selected = mode or value("MODE", "demo").lower()
    live = selected == "live"
    tickets = value("TICKETS_CSV_PATH") if live else ""
    tags = value("EXCLUDED_TAGS", "precommande,preorder").split(",")
    return Settings(
        mode=selected,
        shop_domain=value("SHOPIFY_SHOP_DOMAIN").lower() if live else "",
        access_token=value("SHOPIFY_ACCESS_TOKEN") if live else "",
        lookback_days=number("LOOKBACK_DAYS", 60),
        unfulfilled_hours=number("THRESHOLD_UNFULFILLED_HOURS", 48),
        missing_tracking_hours=number("THRESHOLD_MISSING_TRACKING_HOURS", 72),
        stalled_tracking_hours=number("THRESHOLD_STALLED_TRACKING_HOURS", 72),
        open_return_days=number("THRESHOLD_OPEN_RETURN_DAYS", 5),
        excluded_tags=frozenset(normalize_tag(t) for t in tags if t.strip()),
        slack_webhook_url=value("SLACK_WEBHOOK_URL") if live else "",
        tickets_csv_path=env_file.parent / tickets if tickets else None,
    )
