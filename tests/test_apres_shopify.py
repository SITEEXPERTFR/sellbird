"""Contrat Admin 2026-01 sur transport local simulé, jeton fictif."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from config import Settings
from exporters import export_csv
from mock_recette import DEMO_NOW as NOW
from rules_engine import MISSING, OPEN_RETURN, STALLED, UNFULFILLED, evaluate
from shopify_client import ShopifyError, fetch_orders

SHOP = "example-fixture.myshopify.com"
LIVE = Settings(mode="live", shop_domain=SHOP, access_token="fake-token")
SCOPES = "/admin/oauth/access_scopes.json"
ORDERS = "/admin/api/2026-01/orders.json"
GRAPH = "/admin/api/2026-01/graphql.json"
PAGE = f"https://{SHOP}{ORDERS}?limit=250&page_info=opaque%2Bvalue%3D"


def scopes(*names):
    return httpx.Response(200, json={"access_scopes": [{"handle": n} for n in names]})


def at(hours):
    return (NOW - timedelta(hours=hours)).isoformat()


def rest(n, **changes):
    return {
        "id": n,
        "name": f"#{n}",
        "created_at": at(300),
        "tags": "automne, hiver",
        "test": False,
        "cancelled_at": None,
        "financial_status": "paid",
        "fulfillment_status": None,
        # Ces données hors contrat ne doivent jamais se retrouver dans le CSV ou un log.
        "shipping_address": {"name": "SECRET-ADDRESS"},
        "note": "SECRET-MESSAGE",
        "payment_details": "SECRET-PAYMENT",
        **changes,
    }


def connection(*nodes, cursor=None):
    return {
        "nodes": list(nodes),
        "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
    }


def details(n, **changes):
    return {
        "id": f"gid://shopify/Order/{n}",
        "requiresShipping": True,
        "lineItems": connection(
            {"title": "Sac", "requiresShipping": True},
            {"title": "Carte", "requiresShipping": False},
        ),
        "fulfillments": [],
        "returns": connection(),
        **changes,
    }


def shipment(n, **changes):
    return {
        "id": f"gid://shopify/Fulfillment/{n}",
        "requiresShipping": True,
        "status": "SUCCESS",
        "createdAt": at(120),
        "updatedAt": at(1),
        "deliveredAt": None,
        "inTransitAt": None,
        "displayStatus": "IN_TRANSIT",
        "trackingInfo": [{"number": "SECRET-TRACKING"}],
        "events": connection(),
        **changes,
    }


def request(**changes):
    return {
        "createdAt": at(120),
        "closedAt": None,
        "status": "OPEN",
        "refunds": connection(),
        **changes,
    }


@pytest.mark.asyncio
async def test_realistic_pagination_normalization_and_minimal_data(tmp_path):
    pages, queries = [], []

    def handle(req):
        assert req.url.host == SHOP and req.url.scheme == "https"
        assert req.headers["X-Shopify-Access-Token"] == "fake-token"
        if req.url.path == SCOPES:
            assert req.method == "GET"
            return scopes("read_orders", "read_returns")
        if req.url.path == ORDERS:
            assert req.method == "GET"
            pages.append(str(req.url))
            if len(pages) == 1:
                params = req.url.params
                assert params["status"] == "any" and params["limit"] == "250"
                assert datetime.fromisoformat(params["created_at_min"]) == NOW.astimezone(
                    UTC
                ) - timedelta(days=60)
                assert datetime.fromisoformat(params["created_at_max"]) == NOW
                assert set(params["fields"].split(",")) == {
                    "id",
                    "name",
                    "created_at",
                    "test",
                    "tags",
                    "cancelled_at",
                    "financial_status",
                    "fulfillment_status",
                }
                return httpx.Response(
                    200,
                    headers={"Link": f'<{PAGE}>; rel="next"'},
                    json={
                        "orders": [
                            rest(1, created_at=at(24 * 60)),
                            rest(2, test=True),
                            rest(3, cancelled_at=at(1)),
                            rest(4, financial_status="voided"),
                            rest(5, created_at=at(24 * 60 + 1)),
                            rest(6, financial_status="refunded"),
                            rest(7),
                            rest(8, created_at=at(-1)),
                        ]
                    },
                )
            assert str(req.url) == PAGE  # pas de réapplication des filtres
            return httpx.Response(
                200,
                headers={"Link": f'<{PAGE}>; rel="previous"'},
                json={
                    "orders": [
                        rest(
                            9, fulfillment_status="fulfilled", financial_status="partially_refunded"
                        )
                    ]
                },
            )
        assert req.url.path == GRAPH and req.method == "POST"
        body = json.loads(req.content)
        query, variables = body["query"], body["variables"]
        assert query.strip().startswith("query ")
        for name in (
            "mutation",
            "customer",
            "email",
            "address",
            "phone",
            "note",
            "message",
            "transactions",
            "price",
        ):
            assert name not in query.lower()
        queries.append(variables)
        if "ids" in variables:
            assert "HAPPENED_AT" in query and "createdAt" in query and "refunds" in query
            if len(pages) == 1:
                assert variables["ids"] == ["gid://shopify/Order/1", "gid://shopify/Order/7"]
                nodes = [details(1), details(7, requiresShipping=False)]
            else:
                assert variables["ids"] == ["gid://shopify/Order/9"]
                items = connection({"title": "Sac", "requiresShipping": True}, cursor="articles")
                returns = connection(
                    request(closedAt=at(5)),
                    request(refunds=connection({"id": "SECRET-REFUND"})),
                    cursor="retours",
                )
                fulfillments = [
                    shipment(
                        1,
                        events=connection(
                            {"status": "LABEL_PRINTED", "happenedAt": at(2)}, cursor="scan"
                        ),
                    ),
                    shipment(2, trackingInfo=[{"number": None}]),
                    shipment(3, deliveredAt=at(4)),
                    shipment(4, status="CANCELLED"),
                    shipment(5, inTransitAt=at(3)),
                    shipment(6, requiresShipping=False),
                    shipment(7, events=connection({"status": "IN_TRANSIT", "happenedAt": at(4)})),
                ]
                nodes = [details(9, lineItems=items, returns=returns, fulfillments=fulfillments)]
            return httpx.Response(200, json={"data": {"nodes": nodes}})
        key = variables["after"]
        if key == "articles":
            node = {"lineItems": connection({"title": "Ceinture", "requiresShipping": True})}
        elif key == "retours":
            node = {"returns": connection(request(status="REQUESTED"))}
        else:
            assert key == "scan" and variables["id"] == "gid://shopify/Fulfillment/1"
            node = {"events": connection({"status": "IN_TRANSIT", "happenedAt": at(96)})}
        return httpx.Response(200, json={"data": {"node": node}})

    orders = await fetch_orders(LIVE, NOW, transport=httpx.MockTransport(handle))
    assert len(pages) == 2 and len(queries) == 5
    assert [(o.name, o.article) for o in orders] == [("#1", "Sac"), ("#9", "Sac / Ceinture")]
    assert orders[1].tags == ("automne", "hiver")
    assert len(orders[1].shipments) == 5
    assert orders[1].shipments[0].updated_at.isoformat() == at(1)
    alerts = evaluate(orders, NOW, LIVE, {"#9": 4})
    assert [a.category for a in alerts] == [UNFULFILLED, MISSING, STALLED, OPEN_RETURN]
    assert alerts[2].detail.startswith("4 jours sans scan")
    assert [a.requests for a in alerts] == [None, 4, 4, 4]
    assert "SECRET" not in repr(orders)
    text = export_csv(alerts, NOW, tmp_path).read_text(encoding="utf-8-sig")
    assert "SECRET" not in text and "partially_refunded" not in text and "automne" not in text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "grants",
    [
        ("read_orders",),
        ("read_orders", "read_returns", "write_orders"),
        ("read_orders", "read_returns", "read_all_orders"),
    ],
)
async def test_exact_access_scopes_before_reading_orders(grants):
    def handle(req):
        assert req.url.path == SCOPES
        return scopes(*grants)

    with pytest.raises(ShopifyError, match="uniquement"):
        await fetch_orders(LIVE, NOW, transport=httpx.MockTransport(handle))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        PAGE.replace(SHOP, "other.myshopify.com"),
        PAGE.replace("https:", "http:"),
        PAGE.replace(SHOP, SHOP + ":8080"),
        PAGE.replace(SHOP, "user@" + SHOP),
        PAGE.replace("2026-01", "2026-10"),
        PAGE.split("?")[0],
        "redirect",
        "loop",
    ],
)
async def test_page_must_remain_on_same_shop_version_and_endpoint(bad):
    seen = []

    def handle(req):
        assert req.url.host == SHOP
        if req.url.path == SCOPES:
            return scopes("read_orders", "read_returns")
        seen.append(str(req.url))
        assert len(seen) <= (2 if bad == "loop" else 1)
        if bad == "redirect":
            return httpx.Response(302, headers={"Location": "https://example.org/"})
        link = PAGE if bad == "loop" else bad
        return httpx.Response(200, headers={"Link": f'<{link}>; rel="next"'}, json={"orders": []})

    with pytest.raises(ShopifyError):
        await fetch_orders(LIVE, NOW, transport=httpx.MockTransport(handle))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "problem", ["error", "null", "wrong_id", "partial", "repeat", "http", "version"]
)
async def test_never_publish_partial_data_or_raw_error(problem):
    def handle(req):
        if req.url.path == SCOPES:
            return scopes("read_orders", "read_returns")
        if req.url.path == ORDERS:
            if problem == "http":
                return httpx.Response(403, text="SECRET")
            headers = {"X-Shopify-API-Version": "2026-04"} if problem == "version" else {}
            return httpx.Response(200, headers=headers, json={"orders": [rest(1), rest(2)]})
        result = {"data": {"nodes": [details(1), details(2)]}}
        if problem == "error":
            result["errors"] = [{"message": "SECRET"}]
        if problem == "null":
            result["data"]["nodes"][1] = None
        if problem == "wrong_id":
            result["data"]["nodes"][1] = details(3)
        if problem == "partial":
            result["data"]["nodes"].pop()
        if problem == "repeat":
            if "ids" not in json.loads(req.content)["variables"]:
                result = {"data": {"node": {"returns": connection(cursor="same")}}}
            else:
                result["data"]["nodes"][1]["returns"] = connection(cursor="same")
        return httpx.Response(200, json=result)

    with pytest.raises(ShopifyError) as exc:
        await fetch_orders(LIVE, NOW, transport=httpx.MockTransport(handle))
    assert "SECRET" not in str(exc.value) and "fake-token" not in str(exc.value)
