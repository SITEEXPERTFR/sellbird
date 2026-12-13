"""Shopify Admin 2026-01 : liste REST, puis lectures GraphQL strictement logistiques."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx

from config import Settings
from rules_engine import Order, ReturnRequest, Shipment

API_VERSION = "2026-01"
API = f"/admin/api/{API_VERSION}"
ORDERS_PATH = f"{API}/orders.json"
SCOPES = {"read_orders", "read_returns"}
# Ne pas demander les objets REST imbriqués (adresses, notes, propriétés libres, montants).
FIELDS = "id,name,created_at,tags,test,cancelled_at,financial_status,fulfillment_status"

# Champs et opérations fixes : seules les variables (identifiants et curseurs) changent.
# updatedAt peut être une correction administrative ; seul happenedAt date un événement.
_LINES = """
fragment Articles on Order {
  lineItems(first: 25, after: $after) {
    nodes { title requiresShipping }
    pageInfo { hasNextPage endCursor }
  }
}
"""
_RETURNS = """
fragment Retours on Order {
  returns(first: 10, after: $after) {
    nodes { status createdAt closedAt refunds(first: 1) { nodes { id } } }
    pageInfo { hasNextPage endCursor }
  }
}
"""
_EVENTS = """
fragment Mouvements on Fulfillment {
  events(first: 10, after: $after, sortKey: HAPPENED_AT, reverse: true) {
    nodes { status happenedAt }
    pageInfo { hasNextPage endCursor }
  }
}
"""
_DETAILS = (
    """
query Logistique($ids: [ID!]!, $after: String) {
  nodes(ids: $ids) {
    ... on Order {
      id requiresShipping
      ...Articles
      ...Retours
      fulfillments {
        id status requiresShipping createdAt updatedAt inTransitAt deliveredAt displayStatus
        trackingInfo { number }
        ...Mouvements
      }
    }
  }
}
"""
    + _LINES
    + _RETURNS
    + _EVENTS
)
_MORE = {
    "lineItems": "query Suite($id: ID!, $after: String) { node(id: $id) { ...Articles } }" + _LINES,
    "returns": "query Suite($id: ID!, $after: String) { node(id: $id) { ...Retours } }" + _RETURNS,
    "events": "query Suite($id: ID!, $after: String) { node(id: $id) { ...Mouvements } }" + _EVENTS,
}


class ShopifyError(RuntimeError):
    """Message local uniquement, sans réponse distante, référence client ni jeton."""


def _date(value: str) -> datetime:
    date = datetime.fromisoformat(value)
    if date.utcoffset() is None:
        raise ShopifyError("Horodatage Shopify sans fuseau horaire.")
    return date


async def _read(client: httpx.AsyncClient, url: str | httpx.URL, query: dict | None = None):
    """Trois tentatives sur limitation de débit. Aucune redirection avec le jeton."""
    for attempt in range(3):
        if query is None:
            response = await client.get(url)
        else:
            response = await client.post(url, json=query)
        if response.status_code != 429:
            response.raise_for_status()
            if (
                response.request.url.path.startswith(API)
                and response.headers.get("X-Shopify-API-Version", API_VERSION) != API_VERSION
            ):
                raise ShopifyError("Version Shopify différente de 2026-01. Vérifier l’accès API.")
            payload = response.json()
            errors = payload.get("errors")
            if not errors:
                return response, payload
            if not all(e.get("extensions", {}).get("code") == "THROTTLED" for e in errors):
                raise ShopifyError("Lecture Shopify refusée ou incomplète.")
        if attempt < 2:
            delay = float(response.headers.get("Retry-After", 2 ** (attempt + 1)))
            if not 0 <= delay <= 60:
                break
            await asyncio.sleep(delay)
    raise ShopifyError("Limite Shopify atteinte. Réessayer le relevé plus tard.")


async def _graphql(client: httpx.AsyncClient, operation: str, variables: dict) -> dict:
    _, payload = await _read(
        client, f"{API}/graphql.json", {"query": operation, "variables": variables}
    )
    if not payload.get("data"):
        raise ShopifyError("Lecture logistique Shopify incomplète.")
    return payload["data"]


async def _complete(client: httpx.AsyncClient, parent: dict, field: str) -> None:
    """Ne jamais tronquer silencieusement les articles, retours ou événements d’un objet."""
    page = parent[field]
    cursors = set()
    while page["pageInfo"]["hasNextPage"]:
        cursor = page["pageInfo"]["endCursor"]
        if not cursor or cursor in cursors:
            raise ShopifyError("Pagination logistique Shopify incohérente.")
        cursors.add(cursor)
        data = await _graphql(client, _MORE[field], {"id": parent["id"], "after": cursor})
        page = data["node"][field]
        parent[field]["nodes"].extend(page["nodes"])


def _shipment(item: dict) -> Shipment:
    # Confirmation ou impression d’étiquette : pas une prise en charge physique.
    events = [
        e
        for e in item["events"]["nodes"]
        if e["status"] not in {"CONFIRMED", "LABEL_PRINTED", "LABEL_PURCHASED"}
    ]
    dates = [_date(e["happenedAt"]) for e in events]
    if item["inTransitAt"]:
        dates.append(_date(item["inTransitAt"]))
    status = item["displayStatus"]
    if item["deliveredAt"] or (events and events[0]["status"] == "DELIVERED"):
        status = "DELIVERED"
    number = next(
        (t["number"].strip() for t in item["trackingInfo"] if (t["number"] or "").strip()), None
    )
    return Shipment(
        shipped_at=_date(item["createdAt"]),
        tracking_number=number,
        shipment_status=status,
        updated_at=_date(item["updatedAt"]),
        last_event_at=max(dates, default=None),
    )


def normalize(row: dict, details: dict) -> Order:
    """Réduire aux mêmes champs que la recette ; aucun objet API brut dans le relevé."""
    titles = dict.fromkeys(
        line["title"].strip() for line in details["lineItems"]["nodes"] if line["requiresShipping"]
    )
    if not titles or "" in titles or not row["name"].strip():
        raise ShopifyError("Référence ou article physique manquant.")
    return Order(
        name=row["name"].strip(),
        article=" / ".join(titles),
        created_at=_date(row["created_at"]),
        tags=tuple(t.strip() for t in row["tags"].split(",") if t.strip()),
        fulfillment_status=(row["fulfillment_status"] or "unfulfilled").upper(),
        paid=row["financial_status"] in {"paid", "partially_refunded"},
        shipments=tuple(
            _shipment(f)
            for f in details["fulfillments"]
            if f["requiresShipping"] and f["status"] == "SUCCESS"
        ),
        returns=tuple(
            ReturnRequest(_date(r["createdAt"]), r["status"], bool(r["refunds"]["nodes"]))
            for r in details["returns"]["nodes"]
            if not r["closedAt"]
        ),
    )


def _next_page(response: httpx.Response, domain: str) -> httpx.URL | None:
    links = response.links
    if set(links) - {"next", "previous"}:
        raise ShopifyError("En-tête de pagination Shopify invalide.")
    if "next" not in links:
        return None
    url = httpx.URL(links["next"]["url"])
    # Suivre le curseur opaque tel quel, uniquement sur le même endpoint de la même boutique.
    if (
        url.scheme != "https"
        or url.host != domain
        or url.port is not None
        or url.userinfo
        or url.fragment
        or url.path != ORDERS_PATH
        or not url.params.get("page_info")
    ):
        raise ShopifyError("Lien de pagination Shopify non autorisé.")
    return url


async def _orders(client: httpx.AsyncClient, settings: Settings, now: datetime) -> list[Order]:
    _, access = await _read(client, "/admin/oauth/access_scopes.json")
    if {s["handle"] for s in access["access_scopes"]} != SCOPES:
        raise ShopifyError("Le jeton doit avoir uniquement read_orders et read_returns.")
    until = now.astimezone(UTC)
    since = until - timedelta(days=settings.lookback_days)
    url = client.base_url.join(ORDERS_PATH).copy_merge_params(
        {
            "status": "any",
            "limit": 250,
            "created_at_min": since.isoformat(),
            "created_at_max": until.isoformat(),
            "fields": FIELDS,
        }
    )
    orders = []
    seen_pages = set()
    seen_names = set()
    while url is not None:
        cursor = url.params.get("page_info")
        if cursor in seen_pages:
            raise ShopifyError("Page Shopify répétée.")
        seen_pages.add(cursor)
        response, payload = await _read(client, url)
        url = _next_page(response, settings.shop_domain)
        rows = [
            row
            for row in payload["orders"]
            if not row["test"]
            and not row["cancelled_at"]
            and row["financial_status"] not in {"refunded", "voided"}
            and since <= _date(row["created_at"]) <= until
        ]
        # Petits lots pour limiter le coût GraphQL, indépendants des 250 lignes REST.
        for offset in range(0, len(rows), 10):
            batch = rows[offset : offset + 10]
            ids = [f"gid://shopify/Order/{int(row['id'])}" for row in batch]
            data = await _graphql(client, _DETAILS, {"ids": ids, "after": None})
            for row, gid, node in zip(batch, ids, data["nodes"], strict=True):
                if not node or node["id"] != gid:
                    raise ShopifyError("Commande Shopify inaccessible ou incohérente.")
                if not node["requiresShipping"]:
                    continue
                await _complete(client, node, "lineItems")
                await _complete(client, node, "returns")
                for item in node["fulfillments"]:
                    if item["requiresShipping"] and item["status"] == "SUCCESS":
                        await _complete(client, item, "events")
                order = normalize(row, node)
                if order.name in seen_names:
                    raise ShopifyError("Référence Shopify ambiguë : rapprochement interrompu.")
                seen_names.add(order.name)
                orders.append(order)
    return orders


async def fetch_orders(
    settings: Settings, now: datetime, *, transport: httpx.AsyncBaseTransport | None = None
) -> list[Order]:
    """Retourner le jeu complet ou échouer ; client à usage exclusif de cette boutique."""
    if settings.mode != "live" or now.utcoffset() is None:
        raise ShopifyError("Lecture réservée au mode live avec une date horodatée.")
    async with httpx.AsyncClient(
        base_url=f"https://{settings.shop_domain}",
        headers={"X-Shopify-Access-Token": settings.access_token},
        timeout=30,
        follow_redirects=False,
        trust_env=False,
        transport=transport,
    ) as client:
        try:
            return await _orders(client, settings, now)
        except httpx.HTTPStatusError as exc:
            raise ShopifyError(
                f"Lecture Shopify impossible (HTTP {exc.response.status_code})."
            ) from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError, AttributeError):
            raise ShopifyError(
                "Connexion ou données Shopify incomplètes. Lecture interrompue."
            ) from None
