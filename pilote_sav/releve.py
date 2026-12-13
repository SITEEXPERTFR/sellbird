"""Private, on-demand Shopify → team report. No route in the public web app."""

import argparse
import csv
import os
import re
import tempfile
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import sleep

import httpx

from pilote_sav.dossiers import DEMO_NOW, Delays, Order, Parcel, detect, examples
from sellbird.paths import PROJECT_ROOT
from sellbird.register import _cell

# Only this fixed read operation is sent to Shopify. No customer, address,
# order notes, payment details or message content are requested.
QUERY = """
query Dossiers($after: String, $filter: String!) {
  orders(first: 15, after: $after, sortKey: CREATED_AT, query: $filter) {
    pageInfo { hasNextPage endCursor }
    nodes {
      name createdAt test cancelledAt requiresShipping displayFulfillmentStatus displayFinancialStatus
      fulfillments {
        name status displayStatus requiresShipping deliveredAt createdAt
        trackingInfo { number url company }
        events(last: 1, sortKey: HAPPENED_AT) { nodes { happenedAt } }
      }
      returns(first: 10) {
        pageInfo { hasNextPage }
        nodes { name status createdAt }
      }
    }
  }
}
"""


def _date(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("Horodatage sans fuseau horaire.")
    return dt


def normalize(row: dict, requests: int | None = None) -> Order | None:
    if (
        row["test"]
        or row["cancelledAt"]
        or not row["requiresShipping"]
        or row["displayFinancialStatus"] in {"REFUNDED", "VOIDED"}
    ):
        return None
    parcels = []
    for f in row["fulfillments"]:
        if (
            f["status"] != "SUCCESS"
            or not f["requiresShipping"]
            or f["deliveredAt"]
            or f["displayStatus"]
            in {"DELIVERED", "PICKED_UP", "READY_FOR_PICKUP", "CANCELED", "LABEL_VOIDED"}
        ):
            continue
        tracking = f["trackingInfo"]
        tracked = any(t["number"] or t["url"] for t in tracking)
        carrier = next((t["company"] for t in tracking if t["company"]), "")
        scans = f["events"]["nodes"]
        parcels.append(
            Parcel(
                f"{carrier} {f['name']}".strip(),
                _date(f["createdAt"]),
                tracked,
                _date(scans[-1]["happenedAt"]) if scans else None,
            )
        )
    if row["returns"]["pageInfo"]["hasNextPage"]:
        raise ValueError("Plus de dix retours sur une commande, lecture incomplète.")
    returns = tuple(
        (r["name"], _date(r["createdAt"]))
        for r in row["returns"]["nodes"]
        if r["status"] in {"REQUESTED", "OPEN"}
    )
    return Order(
        row["name"],
        _date(row["createdAt"]),
        awaiting_shipment=row["displayFulfillmentStatus"] == "UNFULFILLED",
        parcels=tuple(parcels),
        open_returns=returns,
        requests=requests,
    )


def shop_domain(value: str) -> str:
    # Validate before using the value as a filename or sending a token anywhere.
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.myshopify\.com", value):
        raise ValueError("Domaine myshopify.com requis.")
    return value


def shopify(
    client: httpx.Client, shop: str, token: str, since: datetime, tickets: dict[str, int]
) -> Iterator[Order]:
    if not token.strip():
        raise ValueError("Domaine myshopify.com ou jeton manquant.")
    url = f"https://{shop_domain(shop)}/admin/api/2026-10/graphql.json"
    variables = {"filter": f"created_at:>='{since.isoformat()}'", "after": None}
    while True:
        response = client.post(
            url,
            headers={"X-Shopify-Access-Token": token},
            json={"query": QUERY, "variables": variables.copy()},
            follow_redirects=False,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("errors") or not payload.get("data"):
            raise ValueError("Lecture Shopify refusée ou incomplète.")
        page = payload["data"]["orders"]
        for row in page["nodes"]:
            order = normalize(row, tickets.get(row["name"]))
            if order:
                yield order
        if not page["pageInfo"]["hasNextPage"]:
            return
        cursor = page["pageInfo"]["endCursor"]
        if not cursor or cursor == variables["after"]:
            raise ValueError("Page Shopify incomplète.")
        variables["after"] = cursor
        # Respect the store's cost budget before requesting the next page.
        cost = payload.get("extensions", {}).get("cost", {})
        quota = cost.get("throttleStatus")
        if quota and quota["restoreRate"] > 0:
            missing = cost["requestedQueryCost"] - quota["currentlyAvailable"]
            if missing > 0:
                sleep(missing / quota["restoreRate"])


def read_tickets(path: Path) -> dict[str, int]:
    """One row per order, exported by a helpdesk or spreadsheet. No message text."""
    counts = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, delimiter=";")
        if rows.fieldnames != ["commande", "demandes"]:
            raise ValueError("En-tête requis : commande;demandes")
        for row in rows:
            key = (row["commande"] or "").strip()
            count = (row["demandes"] or "").strip()
            if not key or key in counts or not count.isdecimal() or None in row:
                raise ValueError("Nombre invalide ou référence manquante ou répétée.")
            counts[key] = int(count)
    return counts


def report(path: Path, orders, now: datetime, delays: Delays) -> Counter:
    """Publish only a complete scan. The previous file survives a failed page."""
    totals = Counter()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", dir=path.parent, newline="", delete=False, encoding="utf-8-sig"
        ) as stream:
            temp = Path(stream.name)
            writer = csv.writer(stream, delimiter=";")
            writer.writerow(
                [
                    "Commande",
                    "Alerte",
                    "Détail",
                    "Référence",
                    "Demandes",
                    "Action à vérifier",
                    "Brouillon à relire",
                    "Relevé",
                ]
            )
            for order in orders:
                for alert in detect(order, now, delays):
                    totals[alert.label] += 1
                    writer.writerow(
                        [
                            _cell(x)
                            for x in (
                                order.number,
                                alert.label,
                                alert.reason,
                                alert.reference,
                                order.requests if order.requests is not None else "Non renseigné",
                                alert.action,
                                alert.draft,
                                now.isoformat(timespec="minutes"),
                            )
                        ]
                    )
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)
    return totals


def notify(client: httpx.Client, webhook: str, totals: Counter):
    """Optional team-only summary: no store, customer or order identifiers."""
    if not re.fullmatch(r"https://hooks\.slack\.com/services/[\w-]+/[\w-]+/[\w-]+", webhook):
        raise ValueError("Webhook Slack non configuré.")
    if totals:
        summary = " · ".join(f"{label} : {n}" for label, n in totals.items())
        result = client.post(
            webhook, json={"text": f"SAV · {summary}. Voir le relevé privé."}, follow_redirects=False
        )
        result.raise_for_status()


def main():
    parser = argparse.ArgumentParser(description="Relevé SAV privé en lecture seule")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--exemple", action="store_true")
    source.add_argument(
        "--boutique", type=shop_domain, help="nom.myshopify.com, jeton dans SAV_SHOPIFY_TOKEN"
    )
    tool = parser.add_mutually_exclusive_group()
    tool.add_argument("--tickets", type=Path, help="Export agrégé CSV : commande;demandes")
    tool.add_argument("--slack", action="store_true", help="Notifier l’équipe (totaux seuls)")
    parser.add_argument("--expedition", type=int, default=48, help="Heures avant expédition")
    parser.add_argument("--suivi", type=int, default=72, help="Heures sans suivi ou sans scan")
    parser.add_argument("--retour", type=int, default=5, help="Jours depuis la demande de retour")
    args = parser.parse_args()
    if args.exemple and (args.slack or args.tickets):
        parser.error("L’exemple est isolé des connexions réelles.")
    now = DEMO_NOW if args.exemple else datetime.now(UTC)
    path = PROJECT_ROOT / "data" / "sav" / f"{args.boutique or 'exemple'}.csv"
    with httpx.Client(timeout=20, trust_env=False) as client:
        try:
            delays = Delays(expedition=args.expedition, suivi=args.suivi, retour=args.retour)
            counts = read_tickets(args.tickets) if args.tickets else {}
            orders = (
                examples()
                if args.exemple
                else shopify(
                    client,
                    args.boutique,
                    os.getenv("SAV_SHOPIFY_TOKEN", ""),
                    now - timedelta(days=60),
                    counts,
                )
            )
            totals = report(path, orders, now, delays)
        except (ValueError, KeyError, TypeError, httpx.HTTPError, OSError, csv.Error):
            # Never print the response body or URL: these can contain credentials.
            parser.error(
                "Relevé interrompu. Vérifier délais, CSV, boutique et droits de lecture. "
                "Le relevé précédent, s’il existe, n’a pas été remplacé."
            )
        print(f"{sum(totals.values())} alerte(s) · {path}")
        if args.slack:
            try:
                notify(client, os.getenv("SAV_SLACK_WEBHOOK", ""), totals)
            except (ValueError, httpx.HTTPError):
                parser.error("Relevé enregistré, notification Slack non confirmée.")


if __name__ == "__main__":
    main()
