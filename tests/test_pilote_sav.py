"""Fictional data only. No store, team webhook, live inbox or sales DB."""

import csv
import json
from collections import Counter
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from pilote_sav import demandes, releve, web
from pilote_sav.dossiers import DEMO_NOW as NOW
from pilote_sav.dossiers import Delays, Order, Parcel, detect, examples
from pilote_sav.prospection import Lead, prepare
from sellbird.config import SellbirdConfig
from sellbird.signals import seed_signal_catalog
from sellbird.state import StateManager


def test_four_exceptions_and_one_normal_order():
    orders = examples()
    assert len(orders) == 5
    alerts = [a for o in orders for a in detect(o, NOW, Delays())]
    assert [a.code for a in alerts] == ["stalled", "return", "missing", "late"]
    assert all(o.number in a.draft for o, a in zip(orders[:4], alerts, strict=True))
    assert not detect(orders[-1], NOW, Delays())
    long = Delays(suivi=97, retour=9, expedition=73)
    assert [a.code for o in orders for a in detect(o, NOW, long)] == ["repeat", "repeat"]


def test_inclusive_thresholds_and_multiple_shipments():
    at = NOW - timedelta(hours=72)
    old = NOW - timedelta(days=5)
    o = Order(
        "#DEMO",
        old,
        parcels=(
            Parcel("package A", old, True, at),
            Parcel("package B", at, False),
            Parcel("package C", old, True, at + timedelta(seconds=1)),
            Parcel("package D", old, True),
        ),
        open_returns=(("R1", old), ("R2", old + timedelta(seconds=1))),
        requests=9,
    )
    alerts = detect(o, NOW, Delays())
    assert [a.reference for a in alerts] == ["package A", "package B", "package D", "R1"]
    assert [a.code for a in alerts] == ["stalled", "missing", "stalled", "return"]
    assert "Aucun scan" in alerts[2].reason
    assert detect(Order("test", at, True), NOW, Delays(expedition=72))[0].code == "late"


def api_order(**changes):
    return {
        "name": "#DEMO",
        "createdAt": (NOW - timedelta(days=9)).isoformat(),
        "requiresShipping": True,
        "test": False,
        "cancelledAt": None,
        "displayFulfillmentStatus": "UNFULFILLED",
        "displayFinancialStatus": "PAID",
        "fulfillments": [],
        "returns": {"nodes": [], "pageInfo": {"hasNextPage": False}},
        **changes,
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("cancelledAt", NOW.isoformat()),
        ("test", True),
        ("requiresShipping", False),
        ("displayFinancialStatus", "REFUNDED"),
        ("displayFinancialStatus", "VOIDED"),
    ],
)
def test_excluded_orders(field, value):
    assert releve.normalize(api_order(**{field: value}), requests=4) is None


def test_exclude_finished_parcels_and_closed_returns():
    age = (NOW - timedelta(days=7)).isoformat()
    parcel = {
        "name": "#DEMO.1",
        "status": "SUCCESS",
        "requiresShipping": True,
        "displayStatus": "IN_TRANSIT",
        "createdAt": age,
        "deliveredAt": None,
        "trackingInfo": [{"number": "SECRET", "url": None, "company": "test"}],
        "events": {"nodes": [{"happenedAt": age}]},
    }
    shipments = [parcel, {**parcel, "deliveredAt": age}, {**parcel, "status": "CANCELLED"}]
    shipments.extend(
        {**parcel, "displayStatus": status}
        for status in ("DELIVERED", "PICKED_UP", "READY_FOR_PICKUP", "CANCELED", "LABEL_VOIDED")
    )
    row = api_order(displayFulfillmentStatus="FULFILLED", fulfillments=shipments)
    row["returns"]["nodes"] = [
        {"name": status, "status": status, "createdAt": age}
        for status in ("OPEN", "REQUESTED", "CLOSED", "CANCELED", "DECLINED")
    ]
    order = releve.normalize(row)
    assert "SECRET" not in str(order)
    assert [a.code for a in detect(order, NOW, Delays())] == ["stalled", "return", "return"]
    row["returns"]["pageInfo"]["hasNextPage"] = True
    with pytest.raises(ValueError, match="incomplète"):
        releve.normalize(row)


def test_only_fixed_read_query_paginates_and_joins_counts(monkeypatch, tmp_path):
    tickets = tmp_path / "counts.csv"
    tickets.write_text("commande;demandes\n#DEMO;3\n#ABSENT;2\n", encoding="utf-8-sig")
    waits = []
    monkeypatch.setattr(releve, "sleep", waits.append)
    seen = []
    since = NOW - timedelta(days=60)

    def handler(request):
        assert request.method == "POST"
        assert request.url.host == "test-fixture.myshopify.com"
        assert request.url.path == "/admin/api/2026-10/graphql.json"
        assert request.headers["X-Shopify-Access-Token"] == "fake"
        payload = json.loads(request.content)
        assert payload["query"] == releve.QUERY
        for term in ("mutation", "customer", "email", "address", "phone", "note"):
            assert term not in releve.QUERY.lower()
        assert since.isoformat() in payload["variables"]["filter"]
        seen.append(payload["variables"]["after"])
        first = len(seen) == 1
        info = {"hasNextPage": first, "endCursor": "cursor" if first else None}
        row = api_order() if first else api_order(test=True)
        return httpx.Response(
            200,
            json={
                "data": {"orders": {"nodes": [row], "pageInfo": info}},
                "extensions": {
                    "cost": {
                        "requestedQueryCost": 20,
                        "throttleStatus": {
                            "currentlyAvailable": 15,
                            "restoreRate": 10,
                        },
                    }
                },
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        orders = list(
            releve.shopify(
                client, "test-fixture.myshopify.com", "fake", since, releve.read_tickets(tickets)
            )
        )
    assert waits == [0.5]
    assert seen == [None, "cursor"]
    assert [(o.number, o.requests) for o in orders] == [("#DEMO", 3)]


@pytest.mark.parametrize(
    "bad",
    [
        "test.myshopify.com.example",
        "../test.myshopify.com",
        "test.example",
        "a.myshopify.com:9090",
        "https://test.myshopify.com",
    ],
)
def test_shop_domain_restriction(bad):
    with pytest.raises(ValueError):
        releve.shop_domain(bad)


@pytest.mark.parametrize(
    "invalid",
    [
        "commande;email\n#A;3",
        "commande;demandes\n#A;1\n#A;2",
        "commande;demandes\n#A;-1",
        "commande;demandes\n#A;1;other",
        "commande;demandes\n#A",
    ],
)
def test_count_file_is_strict(tmp_path, invalid):
    path = tmp_path / "input.csv"
    path.write_text(invalid)
    with pytest.raises(ValueError):
        releve.read_tickets(path)


def test_report_atomic_no_formula_or_partial_data(tmp_path):
    out = tmp_path / "out.csv"
    totals = releve.report(out, [Order("=1+2", NOW - timedelta(days=5), True)], NOW, Delays())
    assert totals == Counter({"Non expédiée": 1})
    with out.open(encoding="utf-8-sig") as src:
        row = next(csv.DictReader(src, delimiter=";"))
    assert row["Commande"] == row["Référence"] == "'=1+2"
    assert row["Demandes"] == "Non renseigné"
    previous = out.read_bytes()

    def partial(request):
        if not json.loads(request.content)["variables"]["after"]:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "orders": {
                            "nodes": [api_order()],
                            "pageInfo": {"hasNextPage": True, "endCursor": "tail"},
                        }
                    }
                },
            )
        return httpx.Response(200, json={"errors": [{"message": "NO"}], "data": {"orders": None}})

    with httpx.Client(transport=httpx.MockTransport(partial)) as client, pytest.raises(ValueError):
        orders = releve.shopify(client, "test-fixture.myshopify.com", "fake", NOW, {})
        releve.report(out, orders, NOW, Delays())
    assert out.read_bytes() == previous and list(tmp_path.iterdir()) == [out]


def test_team_notification_is_summary_only():
    seen = []

    def handler(request):
        assert "X-Shopify-Access-Token" not in request.headers
        seen.append(json.loads(request.content))
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError):
            releve.notify(client, "https://other.example/", Counter(alerts=2))
        url = "https://hooks.slack.com/services/FAKE/TEST/FIXTURE"
        releve.notify(client, url, Counter())
        releve.notify(client, url, Counter({"Suivi absent": 2}))
    assert seen == [{"text": "SAV · Suivi absent : 2. Voir le relevé privé."}]


@pytest.fixture()
def visitor(tmp_path, monkeypatch):
    monkeypatch.setattr(web.app.state, "inbox", tmp_path / "private" / "requests.db")
    monkeypatch.setenv("SAV_SHOPIFY_TOKEN", "not-for-demo")
    with TestClient(web.app) as client:
        yield client


def test_public_simulation_is_isolated(visitor, monkeypatch):
    monkeypatch.setattr(releve, "shopify", lambda *args: pytest.fail("shop accessed"))
    homepage = visitor.get("/")
    assert "Un SAV sans" in homepage.text and "'self'" in homepage.headers["content-security-policy"]
    assert visitor.get("/static/demo.mp4", headers={"range": "bytes=0-20"}).status_code == 206
    r = visitor.get("/api/demo")
    assert len(r.json()) == 5 and r.json()[0]["alerts"][0]["code"] == "stalled"
    assert r.headers["cache-control"] == "no-store"
    assert "not-for-demo" not in r.text
    r = visitor.get("/api/demo?expedition=73&suivi=97&retour=9")
    assert sum(len(o["alerts"]) for o in r.json()) == 2
    for query in ("expedition=0", "suivi=721", "retour=0", "retour=61", "boutique=foo"):
        assert visitor.get(f"/api/demo?{query}").status_code == 422
    for path in (
        "/data/sellbird.db",
        "/static/..%2Fdata/sav/requests.db",
        "/api/companies",
        "/api/demandes",
        "/api/shopify",
        "/.env",
        "/docs",
        "/openapi.json",
        "/campagne.yaml",
    ):
        assert visitor.get(path).status_code in (404, 405)
    assert not web.app.state.inbox.exists()


def test_consent_dedup_retention_and_limits(visitor):
    form = {"boutique": "Atelier Test", "volume": "5-20", "accord": True, "email": "SAV@EXEMPLE.test"}
    for bad in (
        {"accord": False},
        {"accord": 1},
        {"volume": "some"},
        {"email": "a@.test"},
        {"texte_client": "secret"},
        {"boutique": "Test\nname"},
    ):
        r = visitor.post("/api/demandes", json={**form, **bad})
        assert r.status_code == 422 and form["email"] not in r.text and "secret" not in r.text
    assert visitor.post("/api/demandes", json={**form, "junk": "x" * 5000}).status_code == 413
    assert visitor.post("/api/demandes", data=form).status_code == 415
    assert not web.app.state.inbox.exists()
    for _ in range(2):
        r = visitor.post("/api/demandes", json=form)
        assert r.status_code == 201 and r.json() == {"ok": True}
    with demandes.inbox(web.app.state.inbox) as db:
        assert db.execute("SELECT email FROM demandes").fetchall() == [("sav@exemple.test",)]
        db.execute("UPDATE demandes SET created=datetime('now','-31 days')")
    with demandes.inbox(web.app.state.inbox) as db:
        assert db.execute("SELECT count(*) FROM demandes").fetchone() == (0,)
        db.executemany(
            "INSERT INTO demandes(email,boutique,volume) VALUES (?, 'Test', '0-4')",
            [(f"team{i}@example.test",) for i in range(60)],
        )
    assert visitor.post("/api/demandes", json=form).status_code == 429


def lead(**kw):
    return Lead.model_validate(
        {
            "priorite": 1,
            "marque": "Atelier Test",
            "secteur": "Accessoires",
            "site": "https://test.example",
            "indice_shopify": "Mention de la plateforme",
            "preuve_shopify": "[1](https://test.example/mentions)",
            "fait": "Vous acceptez les retours en boutique.",
            "preuve_sav": "https://test.example/retour",
            "email": "contact@test.example",
            "canal": "Accueil",
            "preuve_contact": "https://test.example/contact",
            "cible": "Camille · responsable e-commerce",
            "preuve_cible": "https://test.example/equipe",
            "objet": "Échanges en boutique",
            "question": "Combien de temps prend le rapprochement ?",
            **kw,
        }
    )


@pytest.mark.asyncio
async def test_sellbird_import_off_by_default_and_respects_exclusions(tmp_path):
    with pytest.raises(ValidationError):
        lead(objet="Bad\r\nBcc: company@example.test")
    config = SellbirdConfig.model_validate(
        yaml.safe_load((Path(web.ROOT) / "campagne.yaml").read_text(encoding="utf-8"))
    )
    assert not config.channels.email.enabled and not config.channels.linkedin.enabled
    assert config.channels.email.require_approval and config.channels.email.max_daily_sends == 15
    state = StateManager(str(tmp_path / "test.db"))
    await state.init_db()
    with pytest.raises(ValueError, match="pause"):
        await prepare(state, config, [lead()])
    await state.set_setting("sending_paused", "test")
    config.channels.email.enabled = True
    with pytest.raises(ValueError):
        await prepare(state, config, [lead()])
    config.channels.email.enabled = False
    config.compliance.do_not_contact = ["stop.example"]
    await state.add_suppression("address", "ignored@another.example")
    await state.add_suppression("domain", "blocked.example")
    assert (
        await prepare(
            state,
            config,
            [
                lead(site="https://www.stop.example"),
                lead(email="ignored@another.example"),
                lead(email="team@sub.blocked.example"),
            ],
        )
        == 0
    )
    assert await prepare(state, config, [lead(), lead(), lead(email="other@test.example")]) == 1
    assert await prepare(state, config, [lead()]) == 0
    p = await state.get_prospect_by_email("contact@test.example")
    assert not p.first_name and p.is_company_inbox and not p.email_verified and not p.email_status
    assert "https://test.example/equipe" in p.personalization_notes
    assert await state.get_observations(company_id=p.company_id) == []
    campaigns = await state.get_campaigns_by_status("paused")
    assert len(campaigns) == 1 and campaigns[0].prospect_ids == [p.id]
    body = campaigns[0].sequence[0].body
    assert lead().fait in body and "Camille" not in body and "1 500 €" in body
    assert config.compliance.opt_out_line in body
    await seed_signal_catalog(state)
    await state.set_signal_status("DECISION_MAKER_TITLE", "confirmed")
    team = lead(
        site="https://other.example",
        marque="Boutique fictive",
        email="sav@other.example",
        canal="SAV",
        priorite=2,
    )
    assert await prepare(state, config, [team]) == 1
    p = await state.get_prospect_by_email(team.email)
    assert p.status == "lost" and not p.email_verified
    obs = await state.get_observations(company_id=p.company_id)
    assert (
        len(obs) == 1 and obs[0]["signal_code"] == "DECISION_MAKER_TITLE" and not obs[0]["prospect_id"]
    )
    assert not any(p.id in c.prospect_ids for c in await state.get_campaigns_by_status("paused"))
    assert not await state.get_campaigns_by_status("draft")
    assert await state.get_setting("sending_paused") == "test"
