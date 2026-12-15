"""Cas de contrôle du devis § 04 et de l’offre Après. Toutes les données sont fictives."""

from datetime import datetime, timedelta, timezone

from rules_engine import Alert, Order, ReturnRequest, Shipment

# 10 h en France métropolitaine le 29 décembre. Pas de base de fuseaux à installer sur Windows.
DEMO_NOW = datetime(2026, 12, 29, 10, 0, tzinfo=timezone(timedelta(hours=1)))
DEMO_TICKETS = {"#1048": 3}


def demo_orders() -> list[Order]:
    def ago(hours: int) -> datetime:
        return DEMO_NOW - timedelta(hours=hours)

    return [
        Order(
            "#1048",
            "Pull",
            ago(192),
            "FULFILLED",
            paid=True,
            shipments=(Shipment(ago(96), "DEMO-48", "CONFIRMED", ago(1)),),
        ),
        Order(
            "#1051",
            "Sac",
            ago(144),
            "FULFILLED",
            paid=True,
            shipments=(Shipment(ago(96), None, "FULFILLED", ago(96)),),
        ),
        Order(
            "#1042",
            "Écharpe",
            ago(360),
            "FULFILLED",
            paid=True,
            shipments=(Shipment(ago(312), "DEMO-42", "DELIVERED", ago(264), ago(264)),),
            returns=(ReturnRequest(ago(8 * 24), "OPEN", has_refund=False),),
        ),
        Order("#1054", "Bonnet", ago(72), "UNFULFILLED", paid=True),
        Order(
            "#1058",
            "Chemise",
            ago(144),
            "FULFILLED",
            paid=True,
            shipments=(Shipment(ago(96), "DEMO-58", "IN_TRANSIT", ago(2), ago(2)),),
        ),
    ]


def validate_demo(orders: list[Order], alerts: list[Alert]) -> None:
    """Échec explicite même sous python -O, avant toute publication du CSV."""
    expected = [
        ("#1054", "Bonnet", "Non expédiée", None),
        ("#1051", "Sac", "Suivi absent", None),
        ("#1048", "Pull", "Suivi sans mouvement", 3),
        ("#1042", "Écharpe", "Retour ouvert", None),
    ]
    cases = {(a, b) for a, b, _, _ in expected} | {("#1058", "Chemise")}
    observed = [(a.order_ref, a.article, a.category, a.requests) for a in alerts]
    if len(orders) != 5 or {(o.name, o.article) for o in orders} != cases or observed != expected:
        raise ValueError("Recette non conforme aux cinq cas du devis.")
