"""Après — Un SAV sans dossiers perdus. Aucun envoi client."""

import argparse
import asyncio
import csv
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import httpx

from config import PRIVATE_DIR, ConfigError, Settings, load_config
from exporters import export_csv, notify_slack
from mock_recette import DEMO_NOW, DEMO_TICKETS, demo_orders, validate_demo
from rules_engine import CATEGORIES, evaluate, read_tickets
from shopify_client import ShopifyError, fetch_orders


async def run(settings: Settings, output_dir: Path | None = None, *, excel: bool = False) -> int:
    demo = settings.mode == "demo"
    now = DEMO_NOW if demo else datetime.now().astimezone()
    if demo:
        orders = demo_orders()
        tickets = DEMO_TICKETS
    else:
        tickets = read_tickets(settings.tickets_csv_path) if settings.tickets_csv_path else {}
        orders = await fetch_orders(settings, now)
    alerts = evaluate(orders, now, settings, tickets)
    if demo:
        try:
            validate_demo(orders, alerts)
        except ValueError:
            print(
                "Recette en échec. Vérifier les seuils 48 h / 72 h / 72 h / 5 jours. "
                "Aucun relevé publié.",
                file=sys.stderr,
            )
            return 1

    path = export_csv(alerts, now, output_dir or PRIVATE_DIR / settings.mode)
    counts = Counter(alert.category for alert in alerts)
    affected = {alert.order_ref for alert in alerts}
    print(f"Après | {'DÉMO FICTIVE' if demo else 'LIVE'} | {now.isoformat(timespec='minutes')}")
    print(
        f"Commandes physiques : {len(orders)} | à vérifier : {len(affected)} | "
        f"sans alerte : {len(orders) - len(affected)}"
    )
    print(f"Alertes : {len(alerts)}")
    for category in CATEGORIES:
        print(f"  {category} : {counts[category]}")
    if affected:
        known = affected.intersection(tickets)
        total = sum(tickets[ref] for ref in known) if known else "Non fourni"
        print(
            f"Demandes SAV : {total} | dossiers renseignés : {len(known)}/{len(affected)} "
            "(un seul comptage par commande)."
        )
    if demo:
        print("Recette : 5/5 cas conformes (hors ligne).")
        for order in orders:
            status = next((a.category for a in alerts if a.order_ref == order.name), "Sans alerte")
            print(f"  {order.name} {order.article} : {status}")
    print(f"CSV privé : {path}")
    print("Brouillons à relire. Aucun envoi client ni modification Shopify.")
    if demo or excel:
        # La copie Excel est automatique pour les données fictives, sur demande en live.
        try:
            from excel_sav import export_xlsx

            workbook = export_xlsx(path, now, len(orders), demo=demo)
        except ImportError:
            print(
                "CSV enregistré. Vérifier que le fichier excel_sav.py est présent et qu’openpyxl est installé.",
                file=sys.stderr,
            )
            return 1
        except (OSError, csv.Error, ValueError):
            print(
                "CSV enregistré, copie Excel non créée. Fermer le classeur et vérifier le dossier.",
                file=sys.stderr,
            )
            return 1
        print(f"À ouvrir dans Excel : {workbook}")
    if not demo and settings.slack_webhook_url:
        try:
            await notify_slack(settings.slack_webhook_url, now, counts)
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
            print("CSV enregistré, notification Slack non confirmée.", file=sys.stderr)
            return 1
        print("Slack : heure et totaux des quatre catégories uniquement.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Après | Relevé des exceptions SAV Shopify")
    parser.add_argument("--mode", choices=("demo", "live"), help="Par défaut : MODE ou demo")
    parser.add_argument(
        "--output-dir", type=Path, help="Dossier privé du CSV (défaut : data/sav/<mode>)"
    )
    parser.add_argument(
        "--excel",
        action="store_true",
        help="Créer aussi un classeur .xlsx privé (automatique en démo)",
    )
    args = parser.parse_args(argv)
    try:
        settings = load_config(args.mode)
        return asyncio.run(run(settings, args.output_dir, excel=args.excel))
    except (ConfigError, ShopifyError) as exc:
        print(f"{exc} Aucun nouveau relevé publié.", file=sys.stderr)
    except (ValueError, OSError, csv.Error):
        # Ne jamais afficher une URL, une ligne de fichier, un secret ou le corps d’une réponse.
        print(
            "Relevé interrompu. Vérifier les chemins, les droits et le CSV de tickets "
            "(commande;demandes, une ligne par référence).",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
