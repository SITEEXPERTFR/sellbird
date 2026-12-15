"""Copie Excel du relevé Après. En accès direct, convertir uniquement la démo locale."""

import csv
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from textwrap import wrap

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.page import PageMargins

from exporters import COLUMNS
from rules_engine import MISSING, OPEN_RETURN, STALLED, UNFULFILLED

WIDTHS = (22, 16, 15, 24, 26, 19, 39, 55)
COLORS = {
    UNFULFILLED: ("872F43", "FBECEB"),
    MISSING: ("835011", "FFF2D9"),
    STALLED: ("135B70", "E3F1F5"),
    OPEN_RETURN: ("5D497F", "F0ECF8"),
}


def _cell(sheet, address, value, ink, paper, size=11, *, bold=False, align="center", title=False):
    if ":" in address:
        sheet.merge_cells(address)
    cell = sheet[address.split(":")[0]]
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"  # Même un titre commençant par = est du texte, jamais une formule.
    cell.font = Font(name="Georgia" if title else "Calibri", size=size, bold=bold, color=ink)
    cell.fill = PatternFill("solid", fgColor=paper)
    cell.alignment = Alignment(
        horizontal=align, vertical="center", wrap_text=True, indent=int(align != "center")
    )
    return cell


def _summary(sheet, now, demo, total, counts):
    kind = "DÉMO   /   DONNÉES FICTIVES" if demo else "PRIVÉ   /   ÉQUIPE SAV"
    offset = now.isoformat(timespec="minutes")[-6:]
    _cell(
        sheet, "A1:C1", "Après    /    Relevé SAV", "FFFFFF", "54192B", 20, align="left", title=True
    )
    _cell(sheet, "D1:F1", kind, "F9DCCA", "54192B", 11, bold=True)
    _cell(
        sheet,
        "G1:H1",
        f"{now:%d/%m/%Y   ·   %H:%M}   (UTC{offset})",
        "FFFFFF",
        "54192B",
        12,
        align="right",
    )

    # Les lignes d’une commande portent toutes le même nombre de demandes.
    known = [n for n in counts.values() if n is not None]
    request_label = "Demandes SAV"
    if counts:
        request_label += f"   ·   compteurs fournis : {len(known)}/{len(counts)}"
    stats = (
        ("A", "C", total, "Commandes analysées", "54192B", "F7F2ED"),
        ("D", "E", len(counts), "Commandes à vérifier", "872F43", "FBECEB"),
        ("F", "G", total - len(counts), "Sans alerte", "206247", "E7F3EC"),
        ("H", "H", sum(known) if known else "Non fourni", request_label, "135B70", "E3F1F5"),
    )
    for start, end, number, label, ink, fill in stats:
        for row, value, size in ((2, number, 20), (3, label, 11)):
            address = f"{start}{row}:{end}{row}" if start != end else f"{start}{row}"
            _cell(sheet, address, value, ink, fill, size, bold=True)


def _layout(sheet):
    sheet.sheet_view.showGridLines = False
    sheet.sheet_view.zoomScale = 85
    sheet.sheet_properties.tabColor = "762438"
    sheet.freeze_panes = "C5"
    sheet.print_title_rows = "1:4"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.page_margins = PageMargins(left=0.25, right=0.25, top=0.35, bottom=0.45)
    sheet.print_options.horizontalCentered = True
    sheet.oddFooter.right.text = "Après   /   Relevé SAV     •     &P / &N"
    for i, height in enumerate((44, 31, 24, 33), 1):
        sheet.row_dimensions[i].height = height
    for i, (name, width) in enumerate(zip(COLUMNS, WIDTHS, strict=True), 1):
        col = get_column_letter(i)
        sheet.column_dimensions[col].width = width
        _cell(sheet, f"{col}4", name, "FFFFFF", "762438", 11, bold=True, align="left")


def export_xlsx(source: Path, now: datetime, total: int, *, demo: bool) -> Path:
    """Décoder le CSV UTF-8 avec BOM sans laisser Excel choisir l’encodage à l’ouverture."""
    if source.suffix.lower() != ".csv" or now.utcoffset() is None:
        raise ValueError("CSV et heure du relevé requis.")
    output = source.with_suffix(".xlsx")
    book = Workbook()
    sheet = book.active
    sheet.title = "Relevé SAV"
    book.properties.creator = "Après"
    book.properties.title = "Après — Relevé des exceptions SAV"
    _layout(sheet)
    counts: dict[str, int | None] = {}
    line = 4
    with source.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, delimiter=";", strict=True)
        if next(rows, None) != list(COLUMNS):
            raise ValueError("En-tête du relevé SAV invalide.")
        for line, row in enumerate(rows, 5):
            stamp, ref, article, category, detail, requests, action, draft = row
            if stamp != now.isoformat(timespec="minutes") or category not in COLORS:
                raise ValueError("Horodatage ou catégorie incohérente.")
            if not ref or (requests != "Non fourni" and not requests.isdecimal()):
                raise ValueError("Référence ou compteur invalide.")
            count = None if requests == "Non fourni" else int(requests)
            if counts.setdefault(ref, count) != count or len(counts) > total:
                raise ValueError("Comptage incohérent pour ce relevé.")
            # L’heure locale est une date native ; son décalage est explicite dans le bandeau.
            values = (
                now.replace(tzinfo=None, second=0, microsecond=0),
                ref,
                article,
                category,
                detail,
                requests if count is None else count,
                action,
                draft,
            )
            lines = 1
            for col, value, width in zip("ABCDEFGH", values, WIDTHS, strict=True):
                ink, paper = "32292A", "FFFFFF" if line % 2 else "FCF9F5"
                if col == "D":
                    ink, paper = COLORS[category]
                elif col == "B":
                    ink = "762438"
                elif col == "F":
                    ink = "70666A" if count is None else "135B70"
                cell = _cell(
                    sheet,
                    f"{col}{line}",
                    value,
                    ink,
                    paper,
                    bold=col in "BD" or (col == "F" and count is not None),
                    align="left" if col in "EGH" else "center",
                )
                cell.border = Border(bottom=Side(style="thin", color="E6DCD7"))
                if col == "A":
                    cell.number_format = "dd/mm/yyyy hh:mm"
                elif col == "B":
                    cell.number_format = "@"
                if isinstance(value, str):
                    lines = max(lines, len(wrap(value, width=width - 5)))
            sheet.row_dimensions[line].height = min(409, max(74, 16 * lines + 14))
    _summary(sheet, now, demo, total, counts)
    sheet.auto_filter.ref = f"A4:H{line}"
    sheet.row_dimensions[line + 1].height = 32
    _cell(
        sheet,
        f"A{line + 1}:F{line + 1}",
        "Ne compter les demandes qu’une fois par commande. « Non fourni » ne signifie pas zéro.",
        "614E46",
        "F5EEE8",
        10,
        align="left",
    )
    _cell(
        sheet,
        f"G{line + 1}:H{line + 1}",
        "Vérifier les faits et adapter chaque brouillon avant de répondre.",
        "762438",
        "F5EEE8",
        10,
        bold=True,
        align="left",
    )
    # Excel peut verrouiller la copie ouverte sous Windows : préserver le fichier précédent.
    with NamedTemporaryFile(dir=output.parent, suffix=".xlsx", delete=False) as stream:
        temp = Path(stream.name)
    try:
        book.save(temp)
        temp.replace(output)
    finally:
        book.close()
        temp.unlink(missing_ok=True)
    return output


if __name__ == "__main__":
    # Permet aussi de déposer ce seul fichier dans un pack déjà installé.
    from config import PRIVATE_DIR
    from mock_recette import DEMO_NOW, demo_orders

    path = PRIVATE_DIR / "demo" / f"releve_sav_{DEMO_NOW:%Y%m%d_%H%M}.csv"
    try:
        print(export_xlsx(path, DEMO_NOW, len(demo_orders()), demo=True))
    except (OSError, csv.Error, ValueError):
        raise SystemExit(
            "Fermer Excel, relancer python run.py --mode demo puis réessayer."
        ) from None
