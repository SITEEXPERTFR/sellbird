"""Deterministic triage, shared by the fictional demo and the private store report.

The inputs are logistics events and counts, never customer details or ticket text.
A flag is a prompt to investigate, not a conclusion about a parcel or entitlement.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field


class Delays(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expedition: int = Field(default=48, ge=1, le=720)  # hours
    suivi: int = Field(default=72, ge=1, le=720)  # hours
    retour: int = Field(default=5, ge=1, le=60)  # days


@dataclass(frozen=True)
class Parcel:
    reference: str
    shipped: datetime
    tracked: bool
    last_scan: datetime | None = None


@dataclass(frozen=True)
class Order:
    number: str
    created: datetime
    awaiting_shipment: bool = False
    # Delivered parcels and closed returns are excluded by the source adapter.
    parcels: tuple[Parcel, ...] = ()
    open_returns: tuple[tuple[str, datetime], ...] = ()
    requests: int | None = None  # No count supplied is different from a known zero.


@dataclass(frozen=True)
class Alert:
    code: str
    label: str
    reason: str
    reference: str
    action: str
    draft: str


def _age(delta: timedelta) -> str:
    hours = int(delta.total_seconds() // 3600)
    if hours < 48 or hours % 24:
        return f"{hours} h"
    return f"{hours // 24} jours"


def detect(order: Order, now: datetime, delays: Delays) -> list[Alert]:
    """Do not let one parcel or a return mask another open issue on the order."""
    results = []
    number = order.number
    if order.awaiting_shipment and now - order.created >= timedelta(hours=delays.expedition):
        results.append(
            Alert(
                "late",
                "Non expédiée",
                f"En préparation depuis {_age(now - order.created)}",
                number,
                "Vérifier la date promise et les éventuelles précommandes avec l’atelier.",
                f"Bonjour, nous vérifions la date de départ de votre commande {number} avec notre "
                "équipe de préparation. Nous reviendrons vers vous dès que nous aurons sa confirmation.",
            )
        )
    for parcel in order.parcels:
        since = (parcel.last_scan or parcel.shipped) if parcel.tracked else parcel.shipped
        if now - since < timedelta(hours=delays.suivi):
            continue
        age = _age(now - since)
        if not parcel.tracked:
            results.append(
                Alert(
                    "missing",
                    "Suivi absent",
                    f"Expédiée depuis {age} sans suivi",
                    parcel.reference,
                    "Demander le numéro de suivi au logisticien et vérifier la remise du colis.",
                    f"Bonjour, le suivi de votre commande {number} n’est pas encore disponible. "
                    "Nous le demandons à notre équipe logistique et vous le transmettrons dès réception.",
                )
            )
        else:
            # A lack of scans is not proof that the carrier has lost the package.
            reason = "Sans mouvement" if parcel.last_scan else "Aucun scan disponible"
            results.append(
                Alert(
                    "stalled",
                    "Suivi bloqué",
                    f"{reason} depuis {age}",
                    parcel.reference,
                    "Vérifier le dernier scan auprès du transporteur avant de répondre.",
                    f"Bonjour, nous n’avons pas de mise à jour récente pour votre commande {number}. "
                    "Nous allons vérifier sa position auprès du transporteur et vous tenir au courant.",
                )
            )
    for reference, opened in order.open_returns:
        if now - opened >= timedelta(days=delays.retour):
            results.append(
                Alert(
                    "return",
                    "Retour en attente",
                    f"Ouvert depuis {_age(now - opened)}",
                    reference,
                    "Vérifier le dépôt puis la réception à l’entrepôt avant de valider le retour.",
                    f"Bonjour, votre demande de retour pour la commande {number} est bien enregistrée. "
                    "Nous faisons le point avec notre équipe logistique et vous confirmons la prochaine étape.",
                )
            )
    # One case, not one alert per e-mail. Repeated requests also surface on their
    # own when no logistics threshold has been reached.
    if order.requests is not None and order.requests > 1 and not results:
        results.append(
            Alert(
                "repeat",
                "Demandes répétées",
                f"{order.requests} demandes pour cette commande",
                number,
                "Regrouper les échanges et vérifier la dernière réponse de l’équipe.",
                f"Bonjour, nous avons bien reçu vos messages concernant la commande {number}. "
                "Nous les regroupons pour vous apporter une réponse complète.",
            )
        )
    return results


# A frozen clock makes the same after-Christmas scenario reproducible all year.
DEMO_NOW = datetime(2026, 12, 29, 10, tzinfo=timezone(timedelta(hours=1)))


def examples() -> list[Order]:
    def ago(days):
        return DEMO_NOW - timedelta(days=days)

    return [
        Order(
            "#1048", ago(8), parcels=(Parcel("Colissimo · DÉMO-48", ago(6), True, ago(4)),), requests=3
        ),
        Order("#1042", ago(15), open_returns=(("#1042-R1", ago(8)),), requests=2),
        Order("#1051", ago(6), parcels=(Parcel("Envoi #1051.1", ago(4), False),), requests=1),
        Order("#1054", ago(3), awaiting_shipment=True, requests=1),
        Order(
            "#1058",
            ago(2),
            parcels=(Parcel("Chronopost · DÉMO-58", ago(1), True, ago(0.25)),),
            requests=0,
        ),
    ]


DEMO_DETAILS = {
    "#1048": ("Pull en maille", "pull", "Expédiée le 23 déc.", "Colissimo · dernier scan le 25 déc."),
    "#1042": ("Écharpe en laine", "echarpe", "Livrée le 18 déc.", "Retour demandé le 21 déc."),
    "#1051": ("Sac en cuir", "sac", "Expédiée le 25 déc.", "Numéro de suivi non renseigné"),
    "#1054": ("Bonnet côtelé", "bonnet", "Créée le 26 déc.", "En préparation à l’atelier"),
    "#1058": ("Chemise rayée", "chemise", "Expédiée le 28 déc.", "Chronopost · en transit le 29 déc."),
}


def simulation(delays: Delays) -> list[dict]:
    rows = []
    for order in examples():
        product, image, state, event = DEMO_DETAILS[order.number]
        rows.append(
            {
                "number": order.number,
                "product": product,
                "image": image,
                "state": state,
                "event": event,
                "requests": order.requests,
                "alerts": detect(order, DEMO_NOW, delays),
            }
        )
    return rows
