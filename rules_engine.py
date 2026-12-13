"""Quatre règles calendaires Après. Aucun accès à Shopify, à un modèle ou à un SAV."""

import csv
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from config import Settings, normalize_tag

UNFULFILLED = "Non expédiée"
MISSING = "Suivi absent"
STALLED = "Suivi sans mouvement"
OPEN_RETURN = "Retour ouvert"
CATEGORIES = (UNFULFILLED, MISSING, STALLED, OPEN_RETURN)

# Guide SAV § 02. Ce sont des vérifications, pas des décisions automatiques.
ACTIONS = {
    UNFULFILLED: "Vérifier la promesse, les précommandes et les jours de fermeture avant d’alerter l’atelier.",
    MISSING: "Demander au logisticien le numéro et la confirmation de prise en charge effective.",
    STALLED: "Comparer le dernier événement Shopify au suivi transporteur. Un scan peut manquer.",
    OPEN_RETURN: "Contrôler le dépôt, la réception puis le statut dans le portail. Ne pas déduire un remboursement.",
}
DRAFTS = {
    UNFULFILLED: "Bonjour, nous vérifions avec notre équipe la date de départ de votre commande. Nous reviendrons vers vous dès que nous aurons sa confirmation.",
    MISSING: "Bonjour, nous demandons à notre équipe logistique de vérifier la prise en charge de votre colis et son numéro de suivi. Nous vous tiendrons au courant.",
    STALLED: "Bonjour, nous n’avons pas de mise à jour récente du suivi de votre colis. Nous allons faire le point avec le transporteur et revenir vers vous.",
    OPEN_RETURN: "Bonjour, nous faisons le point avec notre équipe sur votre demande de retour. Nous vous confirmerons la prochaine étape après vérification.",
}


@dataclass(frozen=True)
class Shipment:
    shipped_at: datetime
    tracking_number: str | None = field(repr=False)
    shipment_status: str | None
    updated_at: datetime  # Administratif : ne vaut jamais un événement transporteur.
    last_event_at: datetime | None = None


@dataclass(frozen=True)
class ReturnRequest:
    opened_at: datetime
    status: str
    has_refund: bool = False  # Remboursement rattaché à CE retour, pas à un autre article.


@dataclass(frozen=True)
class Order:
    name: str
    article: str
    created_at: datetime
    fulfillment_status: str
    paid: bool
    tags: tuple[str, ...] = ()
    shipments: tuple[Shipment, ...] = ()
    returns: tuple[ReturnRequest, ...] = ()


@dataclass(frozen=True)
class Alert:
    order_ref: str
    article: str
    category: str
    detail: str
    requests: int | None

    @property
    def action(self) -> str:
        return ACTIONS[self.category]

    @property
    def draft(self) -> str:
        return DRAFTS[self.category]


def read_tickets(path: Path) -> dict[str, int]:
    """Export déjà agrégé : une ligne par commande, aucun texte libre de ticket."""
    counts = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, delimiter=";", strict=True)
        if next(rows, None) != ["commande", "demandes"]:
            raise ValueError("En-tête attendu : commande;demandes.")
        for row in rows:
            if not row:
                continue
            if len(row) != 2:
                raise ValueError("Deux colonnes de tickets attendues.")
            ref, count = (part.strip() for part in row)
            if not ref or ref in counts or not count.isdecimal():
                raise ValueError("Référence absente ou répétée, ou nombre de demandes invalide.")
            counts[ref] = int(count)
    return counts


def _elapsed(now: datetime, since: datetime) -> timedelta:
    if now.utcoffset() is None or since.utcoffset() is None:
        raise ValueError("Horodatage sans fuseau horaire.")
    return now.astimezone(UTC) - since.astimezone(UTC)


def _age(delta: timedelta) -> str:
    hours = delta // timedelta(hours=1)
    days, remainder = divmod(hours, 24)
    if remainder:
        return f"{hours} h"
    return f"{days} jour" if days == 1 else f"{days} jours"


def _issues(order: Order, now: datetime, settings: Settings) -> Iterator[tuple[str, str]]:
    age = _elapsed(now, order.created_at)
    if (
        order.paid
        and order.fulfillment_status == "UNFULFILLED"
        and not order.shipments
        and not any(normalize_tag(tag) in settings.excluded_tags for tag in order.tags)
        and age >= timedelta(hours=settings.unfulfilled_hours)
    ):
        yield UNFULFILLED, f"{_age(age)} en préparation"

    for index, shipment in enumerate(order.shipments, 1):
        if shipment.shipment_status in {
            "DELIVERED",
            "CANCELED",
            "PICKED_UP",
            "READY_FOR_PICKUP",
            "LABEL_VOIDED",
        }:
            continue
        suffix = f" · envoi {index}/{len(order.shipments)}" if len(order.shipments) > 1 else ""
        if not (shipment.tracking_number or "").strip():
            age = _elapsed(now, shipment.shipped_at)
            if age >= timedelta(hours=settings.missing_tracking_hours):
                yield MISSING, f"{_age(age)} depuis l’expédition, sans numéro de suivi{suffix}"
        else:
            # À défaut de premier scan, le délai court depuis l’expédition Shopify.
            last = max(shipment.shipped_at, shipment.last_event_at or shipment.shipped_at)
            age = _elapsed(now, last)
            if age >= timedelta(hours=settings.stalled_tracking_hours):
                yield STALLED, f"{_age(age)} sans scan{suffix}"

    for index, request in enumerate(order.returns, 1):
        if request.status not in {"OPEN", "REQUESTED"} or request.has_refund:
            continue
        age = _elapsed(now, request.opened_at)
        if age >= timedelta(days=settings.open_return_days):
            suffix = f" · retour {index}/{len(order.returns)}" if len(order.returns) > 1 else ""
            yield OPEN_RETURN, f"Ouvert depuis {_age(age)}{suffix}"


def evaluate(
    orders: Iterable[Order],
    now: datetime,
    settings: Settings,
    tickets: Mapping[str, int] | None = None,
) -> list[Alert]:
    """Une ligne par exception, regroupées dans l’ordre du guide, y compris en multi-colis."""
    by_category: dict[str, list[Alert]] = {category: [] for category in CATEGORIES}
    counts = tickets or {}
    for order in orders:
        # Le compteur est une propriété de la commande, jamais un déclencheur.
        for category, detail in _issues(order, now, settings):
            by_category[category].append(
                Alert(order.name, order.article, category, detail, counts.get(order.name))
            )
    return [alert for category in CATEGORIES for alert in by_category[category]]
