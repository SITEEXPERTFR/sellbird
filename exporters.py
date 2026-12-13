"""Relevé privé Excel FR et notification facultative limitée à quatre compteurs."""

import csv
import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from config import SLACK_URL
from rules_engine import CATEGORIES, Alert

COLUMNS = (
    "Relevé",
    "Commande",
    "Article",
    "Catégorie",
    "Âge / Détail",
    "Demandes SAV",
    "Action conseillée",
    "Brouillon de réponse",
)


def _excel_text(text: str, *, reference: bool = False) -> str:
    # Pas de formule ="...". #1048 est déjà du texte ; protéger aussi les préfixes
    # personnalisés, les zéros initiaux et les titres interprétables comme formules.
    value = re.sub(r"[\x00-\x1f\x7f\ufeff]", " ", text).strip()
    if value.startswith(("=", "+", "-", "@")) or (reference and value[:1].isdigit()):
        return "'" + value
    return value


def export_csv(alerts: Iterable[Alert], now: datetime, directory: Path) -> Path:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"releve_sav_{now:%Y%m%d_%H%M}.csv"
    temp = None
    try:
        # Même volume pour un remplacement atomique. Fermer avant replace sous Windows.
        with NamedTemporaryFile(
            mode="w", encoding="utf-8-sig", newline="", dir=directory, delete=False
        ) as stream:
            temp = Path(stream.name)
            writer = csv.writer(stream, delimiter=";")
            writer.writerow(COLUMNS)
            for alert in alerts:
                writer.writerow(
                    (
                        now.isoformat(timespec="minutes"),
                        _excel_text(alert.order_ref, reference=True),
                        _excel_text(alert.article),
                        alert.category,
                        alert.detail,
                        alert.requests if alert.requests is not None else "Non fourni",
                        alert.action,
                        alert.draft,
                    )
                )
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)
    return path


async def notify_slack(
    webhook: str,
    now: datetime,
    counts: Mapping[str, int],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    """Liste blanche : ni objet Order/Alert, ni chemin, ni texte venant de la boutique."""
    if not SLACK_URL.fullmatch(webhook):
        raise ValueError("Webhook Slack invalide.")
    lines = [now.isoformat(timespec="minutes")]
    for category in CATEGORIES:
        total = counts.get(category, 0)
        if type(total) is not int or total < 0:
            raise ValueError("Compteur Slack invalide.")
        lines.append(f"{category} : {total}")
    async with httpx.AsyncClient(
        timeout=10, trust_env=False, follow_redirects=False, transport=transport
    ) as client:
        result = await client.post(webhook, json={"text": "\n".join(lines)})
        if result.status_code != 200 or result.text.strip() != "ok":
            raise ValueError("Notification Slack non confirmée.")
