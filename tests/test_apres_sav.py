"""Recette privée Après : uniquement des données fictives, aucun appel réseau."""

import codecs
import csv
import json
from dataclasses import replace
from datetime import UTC, timedelta

import httpx
import pytest
from openpyxl import load_workbook

import run
from config import ConfigError, Settings, load_config
from excel_sav import export_xlsx
from exporters import COLUMNS, export_csv, notify_slack
from mock_recette import DEMO_NOW as NOW
from mock_recette import DEMO_TICKETS, demo_orders, validate_demo
from rules_engine import (
    CATEGORIES,
    MISSING,
    OPEN_RETURN,
    STALLED,
    UNFULFILLED,
    Order,
    ReturnRequest,
    Shipment,
    evaluate,
    read_tickets,
)
from shopify_client import ShopifyError

DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
SHOP = "example-fixture.myshopify.com"
WEBHOOK = "https://hooks.slack.com/services/TEST/TEST/not-a-secret"
LIVE = Settings(mode="live", shop_domain=SHOP, access_token="not-a-secret")


def test_demo_offline_with_live_environment(monkeypatch, tmp_path, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("Aucun client HTTP ni fichier de tickets pendant la démo")

    env_file = tmp_path / ".env"
    env_file.write_text(f"MODE=live\nSLACK_WEBHOOK_URL={WEBHOOK}\nTICKETS_CSV_PATH=absent.csv\n")
    monkeypatch.setattr(run, "load_config", lambda mode: load_config(mode, env_file))
    monkeypatch.setattr(run, "read_tickets", forbidden)
    monkeypatch.setattr(httpx, "AsyncClient", forbidden)
    assert run.main(["--mode", "demo", "--output-dir", str(tmp_path)]) == 0
    summary = capsys.readouterr().out
    assert "5/5" in summary and "#1058 Chemise : Sans alerte" in summary
    path = tmp_path / "releve_sav_20261229_1000.csv"
    assert path.read_bytes().startswith(codecs.BOM_UTF8)
    with path.open(encoding="utf-8-sig", newline="") as f:
        header, *rows = csv.reader(f, delimiter=";")
    assert (
        header
        == [
            "Relevé",
            "Commande",
            "Article",
            "Catégorie",
            "Âge / Détail",
            "Demandes SAV",
            "Action conseillée",
            "Brouillon de réponse",
        ]
        == list(COLUMNS)
    )
    assert [r[1:4] for r in rows] == [
        ["#1054", "Bonnet", "Non expédiée"],
        ["#1051", "Sac", "Suivi absent"],
        ["#1048", "Pull", "Suivi sans mouvement"],
        ["#1042", "Écharpe", "Retour ouvert"],
    ]
    assert [r[5] for r in rows] == ["Non fourni", "Non fourni", "3", "Non fourni"]
    assert rows[2][4] == "4 jours sans scan" and rows[3][4] == "Ouvert depuis 8 jours"
    assert all(
        r[0] == "2026-12-29T10:00+01:00" and r[6] and r[7].startswith("Bonjour") for r in rows
    )
    assert "#1058" not in path.read_text(encoding="utf-8-sig")
    assert "DEMO-" not in path.read_text(encoding="utf-8-sig")

    workbook = load_workbook(path.with_suffix(".xlsx"))
    sheet = workbook.active
    assert sheet.freeze_panes == "C5" and sheet.auto_filter.ref == "A4:H8"
    assert [c.value for c in sheet[4]] == header
    assert [sheet[f"{col}2"].value for col in "ADFH"] == [5, 4, 1, 3]
    assert sheet["C8"].value == "Écharpe" and sheet["D5"].value == "Non expédiée"
    for i, row in enumerate(rows, 5):
        assert sheet[f"A{i}"].value == NOW.replace(tzinfo=None)
        assert [str(c.value) for c in sheet[i][1:]] == row[1:]
        assert sheet[f"B{i}"].number_format == "@"
        assert sheet[f"H{i}"].alignment.wrap_text and sheet.row_dimensions[i].height >= 70
    assert not any(c.data_type == "f" for row in sheet for c in row)
    workbook.close()


def test_excel_copy_deduplicates_counts_and_keeps_source(tmp_path):
    order = replace(demo_orders()[0], returns=(ReturnRequest(NOW - 6 * DAY, "OPEN"),))
    alerts = evaluate([order], NOW, Settings(), DEMO_TICKETS)
    path = export_csv(alerts, NOW, tmp_path)
    before = path.read_bytes()
    result = export_xlsx(path, NOW, 1, demo=False)
    assert path.read_bytes() == before
    book = load_workbook(result)
    sheet = book.active
    assert sheet["F5"].value == sheet["F6"].value == 3
    assert sheet["D2"].value == 1 and sheet["H2"].value == 3
    assert "PRIVÉ" in sheet["D1"].value
    book.close()
    # Une copie mal décodée/réenregistrée ne remplace pas le dernier classeur valide.
    previous = result.read_bytes()
    path.write_text("RelevÃ©;Commande", encoding="utf-8-sig")
    with pytest.raises(ValueError):
        export_xlsx(path, NOW, 1, demo=False)
    assert result.read_bytes() == previous


def test_excel_empty_report(tmp_path):
    path = export_csv([], NOW, tmp_path)
    book = load_workbook(export_xlsx(path, NOW, 2, demo=False))
    assert book.active["F2"].value == 2 and book.active["H2"].value == "Non fourni"
    assert book.active.auto_filter.ref == "A4:H4"
    book.close()


def test_acceptance_fails_on_missing_or_duplicate_alert():
    orders = demo_orders()
    rows = evaluate(orders, NOW, Settings(), DEMO_TICKETS)
    validate_demo(orders, rows)
    for bad in (rows[:-1], [*rows, rows[0]], [*rows, replace(rows[0], order_ref="#1058")]):
        with pytest.raises(ValueError):
            validate_demo(orders, bad)


def test_inclusive_thresholds_offsets_split_shipments_and_matching():
    at = NOW.astimezone(UTC) - 72 * HOUR
    just_before = timedelta(seconds=1)
    shipments = (
        Shipment(at - DAY, "test", "IN_TRANSIT", NOW, at),
        Shipment(at, "  ", None, NOW, NOW),
        Shipment(at - DAY, "test", "IN_TRANSIT", NOW, at + just_before),
        Shipment(at + just_before, None, None, NOW),
        Shipment(at, "test", "DELIVERED", at),
        Shipment(at, None, "READY_FOR_PICKUP", at),
    )
    returns = (
        ReturnRequest(NOW - 5 * DAY, "REQUESTED"),
        ReturnRequest(NOW - 5 * DAY + just_before, "OPEN"),
        ReturnRequest(NOW - 8 * DAY, "CLOSED"),
        ReturnRequest(NOW - 8 * DAY, "DECLINED"),
        ReturnRequest(NOW - 8 * DAY, "OPEN", has_refund=True),
    )
    order = Order(
        "#01", "Article", NOW - 12 * DAY, "PARTIAL", True, shipments=shipments, returns=returns
    )
    other = Order("#02", "Autre", NOW - 48 * HOUR, "UNFULFILLED", True)
    rows = evaluate([order, other], NOW, Settings(), {"#01": 7, "#02": 0})
    assert [a.category for a in rows] == list(CATEGORIES)
    assert [a.requests for a in rows] == [0, 7, 7, 7]
    assert "envoi 2/6" in rows[1].detail and "envoi 1/6" in rows[2].detail
    assert not evaluate([order, other], NOW - just_before, Settings())
    assert [a.category for a in evaluate([order], NOW, Settings(missing_tracking_hours=100))] == [
        STALLED,
        OPEN_RETURN,
    ]
    assert [a.category for a in evaluate([order], NOW, Settings(stalled_tracking_hours=100))] == [
        MISSING,
        OPEN_RETURN,
    ]


def test_preorders_unpaid_and_repeated_tickets_alone_are_not_alerts():
    _, _, _, bonnet, chemise = demo_orders()
    orders = [replace(bonnet, tags=(tag,)) for tag in (" PREORDER ", "Précommande")]
    orders.extend([replace(bonnet, paid=False), chemise])
    assert evaluate(orders, NOW, Settings(), {chemise.name: 25}) == []
    assert (
        evaluate([replace(bonnet, tags=("pas-preorder",))], NOW, Settings())[0].category
        == UNFULFILLED
    )


@pytest.mark.parametrize(
    "bad",
    [
        "commande;demandes;texte\n#1;2;x",
        "commande;demandes\n#1;2;extra",
        "commande;demandes\n#1;2\n#1;3",
        "commande;demandes\n#1;-1",
        "commande;demandes\n;2",
        "commande;demandes\n#1;1.5",
    ],
)
def test_reject_unaggregated_or_private_ticket_columns(tmp_path, bad):
    path = tmp_path / "tickets.csv"
    path.write_text(bad, encoding="utf-8-sig")
    with pytest.raises(ValueError):
        read_tickets(path)


def test_excel_literals_and_atomicity(tmp_path):
    raw = replace(demo_orders()[3], name="0007", article="\t=1+1;test", tags=("PRIVATE",))
    alerts = evaluate([raw], NOW, Settings())
    report = export_csv(alerts, NOW, tmp_path)
    original = report.read_bytes()
    with report.open(encoding="utf-8-sig", newline="") as f:
        _, row = csv.reader(f, delimiter=";")
    assert row[1:3] == ["'0007", "'=1+1;test"]
    assert b"PRIVATE" not in original

    def interrupted():
        yield alerts[0]
        raise OSError("test")

    with pytest.raises(OSError):
        export_csv(interrupted(), NOW, tmp_path)
    assert report.read_bytes() == original and list(tmp_path.iterdir()) == [report]


def test_configuration_defaults_overrides_and_private_fields(monkeypatch, tmp_path):
    var = tmp_path / ".env"
    for key in ("MODE", "THRESHOLD_UNFULFILLED_HOURS", "LOOKBACK_DAYS", "EXCLUDED_TAGS"):
        monkeypatch.delenv(key, raising=False)
    assert load_config(env_file=var) == Settings()
    var.write_text(
        f"MODE=live\nSHOPIFY_SHOP_DOMAIN={SHOP}\nSHOPIFY_ACCESS_TOKEN=not-a-secret\n"
        "TICKETS_CSV_PATH=tickets.csv\nTHRESHOLD_UNFULFILLED_HOURS=49\nEXCLUDED_TAGS=Précommande, test\n",
        encoding="utf-8-sig",
    )
    monkeypatch.setenv("THRESHOLD_UNFULFILLED_HOURS", "51")
    cfg = load_config(env_file=var)
    assert cfg.excluded_tags == {"precommande", "test"}
    assert cfg.mode == "live" and cfg.unfulfilled_hours == 51 and "not-a-secret" not in repr(cfg)
    assert cfg.tickets_csv_path == tmp_path / "tickets.csv"
    assert load_config("demo", var).access_token == ""
    monkeypatch.setenv("LOOKBACK_DAYS", "61")
    with pytest.raises(ConfigError):
        load_config(env_file=var)


@pytest.mark.parametrize(
    "change",
    [
        {"mode": "other"},
        {"open_return_days": 0},
        {"missing_tracking_hours": -1},
        {"access_token": ""},
        {"shop_domain": "other.example.com"},
        {"shop_domain": "a.myshopify.com.test"},
        {"shop_domain": "https://a.myshopify.com"},
        {"shop_domain": "a.test@b.myshopify.com"},
        {"slack_webhook_url": "https://hooks.slack.com.test/services/a/b/c"},
        {"slack_webhook_url": WEBHOOK, "tickets_csv_path": "tickets.csv"},
    ],
)
def test_invalid_settings(change):
    with pytest.raises(ConfigError):
        replace(LIVE, **change)


@pytest.mark.asyncio
async def test_live_totals_count_per_order_not_per_alert(monkeypatch, tmp_path, capsys):
    tickets = tmp_path / "compteurs.csv"
    tickets.write_text("commande;demandes\n#1048;3\n#9999;10\n", encoding="utf-8-sig")

    async def fixed(settings, now):
        parcel = Shipment(now - 4 * DAY, None, None, now)
        request = ReturnRequest(now - 8 * DAY, "OPEN")
        return [
            Order(
                "#1048",
                "Article",
                now - 10 * DAY,
                "FULFILLED",
                True,
                shipments=(parcel,),
                returns=(request,),
            )
        ]

    monkeypatch.setattr(run, "fetch_orders", fixed)
    assert await run.run(replace(LIVE, tickets_csv_path=tickets), tmp_path) == 0
    assert not list(tmp_path.glob("*.xlsx"))  # Pas de copie live implicite.
    output = capsys.readouterr().out
    assert "Demandes SAV : 3" in output and "1/1" in output and "#1048" not in output
    with next(tmp_path.glob("releve_*.csv")).open(encoding="utf-8-sig", newline="") as stream:
        assert [r["Demandes SAV"] for r in csv.DictReader(stream, delimiter=";")] == ["3", "3"]
    assert await run.run(replace(LIVE, tickets_csv_path=tickets), tmp_path, excel=True) == 0
    book = load_workbook(next(tmp_path.glob("releve_*.xlsx")))
    assert book.active["H2"].value == 3 and "PRIVÉ" in book.active["D1"].value
    book.close()


@pytest.mark.asyncio
async def test_slack_strict_allowlist():
    seen = []

    def handler(request):
        assert request.method == "POST" and str(request.url) == WEBHOOK
        assert "X-Shopify-Access-Token" not in request.headers
        seen.append(json.loads(request.content))
        return httpx.Response(200, text="ok")

    await notify_slack(
        WEBHOOK, NOW, {MISSING: 2, "#1048 SECRET": 777}, transport=httpx.MockTransport(handler)
    )
    assert seen == [
        {
            "text": "2026-12-29T10:00+01:00\nNon expédiée : 0\nSuivi absent : 2\n"
            "Suivi sans mouvement : 0\nRetour ouvert : 0"
        }
    ]
    with pytest.raises(ValueError):
        await notify_slack(
            WEBHOOK, NOW, {MISSING: "secret"}, transport=httpx.MockTransport(handler)
        )
    assert len(seen) == 1


def test_no_partial_report_or_slack_after_shopify_error(monkeypatch, tmp_path, capsys):
    async def unavailable(*_):
        raise ShopifyError("Lecture Shopify incomplète.")

    monkeypatch.setattr(run, "load_config", lambda _: replace(LIVE, slack_webhook_url=WEBHOOK))
    monkeypatch.setattr(run, "fetch_orders", unavailable)
    monkeypatch.setattr(run, "notify_slack", lambda *_: pytest.fail("Pas de notification"))
    assert run.main(["--mode", "live", "--output-dir", str(tmp_path)]) == 1
    assert not list(tmp_path.iterdir())
    assert "not-a-secret" not in capsys.readouterr().err
