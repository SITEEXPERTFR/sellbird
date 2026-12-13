"""Préparation locale du classeur privé Après du 13/12/2026. Aucune connexion ni envoi."""

import argparse
import re
import sys
from copy import copy
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.hyperlink import Hyperlink

SOURCE = "Apres-Prospection.xlsx"
OUTPUT = "Apres-Prospection-Pret.xlsx"
PRIORITY = "Priorite_Lundi"
MONDAY = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 16, 18)
# Oppositions relevées après la création du classeur du 13/12. Conserver les
# dossiers pour audit, sans permettre de contourner l’exclusion par un autre canal.
OPPOSITIONS = frozenset({1, 3, 7, 10, 13, 18})
EMAIL_HEADER = "Message Email sans prix (V1)"
NOTE_HEADER = "Note LinkedIn (< 300 car.)"
PRICE = "Le pilote est à 1 500 € sur devis, avec une installation en 3 à 5 jours."
STOP_FILL = PatternFill("solid", fgColor="F9E5E0")


@dataclass(frozen=True)
class Record:
    number: int
    row: int
    brand: str
    decision_maker: str
    profile: str
    url: str | None
    address: str
    channel: str
    excluded_mailbox: bool
    stop: bool
    subject: str
    email: str
    note: str | None

    @property
    def review(self) -> str:
        if self.stop:
            status = "STOP · Ne pas contacter\nOpposition ou exclusion, tous canaux."
        else:
            status = "À vérifier\nRôle et usage professionnel à confirmer."
        if self.excluded_mailbox:
            return f"{status}\nBoîte {self.channel} : ne pas utiliser."
        return f"{status}\nBoîte : {self.channel}."


def _index(sheet) -> dict[int, tuple]:
    # Lignes 1 à 4 : titre, avertissement, navigation et en-têtes. Ignorer le pied.
    rows = {}
    for row in sheet.iter_rows(min_row=5):
        number = row[0].value
        if type(number) is int:
            if number in rows:
                raise ValueError("Identifiant en double dans le classeur.")
            rows[number] = row
    if set(rows) != set(range(1, 31)):
        raise ValueError("Les identifiants 1 à 30 du classeur d’origine sont requis.")
    return rows


def _uncite(value: str) -> str:
    return re.sub(r"\s*\[\d+\]\s*$", "", value).strip()


def _email_v1(body: str) -> str:
    if body.count(PRICE) != 1:
        raise ValueError("Phrase tarifaire absente ou répétée dans un original.")
    before, _, after = body.partition(PRICE)
    email = before + after.lstrip(" ")
    if "10 minutes" not in email or "€" in email or "1 500" in email:
        raise ValueError("Vérifier l’invitation de 10 minutes ou le prix résiduel.")
    return email


def _linkedin(profile_cell, fact: str, email: str) -> tuple[str, str | None, str | None]:
    # Cibles ! F contient le nom du profil, qui n’est pas forcément le décideur en C.
    if not profile_cell.hyperlink:
        if profile_cell.value != "Non repéré":
            raise ValueError("Vérifier les profils sans lien dans Cibles, colonne F.")
        return "Non repéré", None, None
    url = profile_cell.hyperlink.target
    if not re.fullmatch(r"https://(?:[a-z]+\.)?linkedin\.com/in/\S+", url or ""):
        raise ValueError("Lien de profil LinkedIn inattendu.")
    profile = _uncite(profile_cell.value)
    paragraph = next((p for p in email.split("\n\n") if p.startswith(fact)), "")
    if not profile or not fact or not paragraph.endswith("?"):
        raise ValueError("Fait public et question personnalisée à vérifier.")
    note = (
        f"Bonjour {profile.split()[0]},\n{paragraph}\n"
        "Je peux vous montrer Après en 10 min sur un cas fictif."
    )
    if len(note) >= 300:
        raise ValueError("Note LinkedIn trop longue : ne pas tronquer le fait public.")
    return profile, url, note


def _records(book) -> dict[int, Record]:
    targets, drafts, sources, tracking = (
        _index(book[name]) for name in ("Cibles", "Brouillons", "Sources", "Suivi")
    )
    records = {}
    for number, draft in drafts.items():
        target, source, state = targets[number], sources[number], tracking[number]
        brand = draft[1].value
        if any(row[1].value != brand for row in (target, source, state)):
            raise ValueError("Marques incohérentes pour un même identifiant.")
        email = _email_v1(draft[3].value)
        profile, url, note = _linkedin(target[5], target[3].value, email)
        # Le lien de Sources ! D mène à la preuve, pas à une adresse mailto.
        address = _uncite(source[3].value)
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", address):
            raise ValueError("Adresse publiée introuvable dans Sources, colonne D.")
        records[number] = Record(
            number=number,
            row=draft[0].row,
            brand=brand,
            decision_maker=target[2].value,
            profile=profile,
            url=url,
            address=address,
            channel=source[2].value.splitlines()[0],
            excluded_mailbox=(
                "Ne pas utiliser" in source[2].value or "Boîte exclue" in target[4].value
            ),
            stop=number in OPPOSITIONS or state[2].value in {"Opposition", "Écarté"},
            subject=draft[2].value,
            email=email,
            note=note,
        )
    if sum(r.note is not None for r in records.values()) != 20:
        raise ValueError("Le classeur du 13/12 doit contenir 20 profils professionnels.")
    return records


def _put(sheet, address, value, template):
    cell = sheet[address]
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"  # Tout nouveau contenu est littéral, jamais une formule.
    cell._style = copy(template._style)
    return cell


def _nav(sheet, address, text, target, style):
    cell = _put(sheet, address, text, style)
    cell.hyperlink = Hyperlink(ref=address, location=f"'{target}'!A1", display=text)


def _append_drafts(sheet, records: dict[int, Record]) -> None:
    sheet.column_dimensions["G"].width = 83
    sheet.column_dimensions["H"].width = 49
    sheet.auto_filter.ref = "A4:H34"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth = 1
    for row in (1, 2, 35):
        sheet.merge_cells(f"G{row}:H{row}")
    _put(sheet, "G1", "Premier contact    /    10 minutes sur un cas fictif", sheet["A1"])
    stopped = ", ".join(str(n) for n in sorted(records) if records[n].stop)
    _put(
        sheet,
        "G2",
        f"Ne pas contacter : n° {stopped} (en rouge). Vérifier le canal avant tout échange.",
        sheet["A2"],
    )
    _nav(sheet, "G3", "Revue du lundi 14 décembre →", PRIORITY, sheet["B3"])
    _nav(sheet, "H3", "Profils professionnels →", "Cibles", sheet["B3"])
    _put(sheet, "G4", EMAIL_HEADER, sheet["D4"])
    _put(sheet, "H4", NOTE_HEADER, sheet["D4"])
    for record in records.values():
        for col, text in (("G", record.email), ("H", record.note)):
            cell = _put(sheet, f"{col}{record.row}", text, sheet[f"D{record.row}"])
            if record.stop:
                cell.fill = STOP_FILL
    _put(
        sheet,
        "G35",
        "Une note vide indique qu’aucun profil n’a été repéré. Ne pas deviner un nom ou une adresse.",
        sheet["A35"],
    )


def _priority(book, records: dict[int, Record]) -> None:
    drafts = book["Brouillons"]
    sheet = book.create_sheet(PRIORITY)
    sheet.sheet_view.showGridLines = False
    sheet.sheet_view.zoomScale = 75
    sheet.sheet_properties.tabColor = "762438"
    sheet.freeze_panes = "D5"  # La décision reste visible même en copiant le message.
    sheet.auto_filter.ref = f"A4:I{4 + len(MONDAY)}"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.page_margins = copy(drafts.page_margins)
    sheet.print_options.horizontalCentered = True
    sheet.print_title_rows = "1:4"
    sheet.oddFooter.left.text = "APRÈS   /   PRIVÉ   •   NE PAS DIFFUSER"
    sheet.oddFooter.right.text = "Revue du lundi    /    &P sur &N"
    for i, width in enumerate((8, 22, 27, 26, 24, 34, 48, 25, 82), 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    for i, height in enumerate((46, 39, 27, 36), 1):
        sheet.row_dimensions[i].height = height

    selected = [records[n] for n in MONDAY]
    n_profiles = sum(bool(r.url) for r in selected)
    n_stops = sum(r.stop for r in selected)
    banners = (
        ("A1:C1", "Après    /    Lundi 14 déc."),
        (
            "D1:F1",
            f"{len(selected)} dossiers    ·    {n_profiles} profils    ·    {n_stops} exclusions",
        ),
        ("G1:I1", "Premier échange    /    Une démo de 10 minutes"),
        ("A2:C2", "Revue privée du 14 décembre 2026. Aucun envoi."),
        (
            "D2:F2",
            "Un profil peut être un autre relais que le décideur. Les adresses publiées ne sont ni vérifiées ni attribuées à une personne.",
        ),
        (
            "G2:I2",
            "Avant tout contact : confirmer la source, le rôle, le canal professionnel et l’absence d’opposition ou de doublon. Ajouter identité, signature et information sur les données.",
        ),
    )
    for span, label in banners:
        sheet.merge_cells(span)
        address = span.split(":")[0]
        cell = _put(sheet, address, label, drafts[f"A{address[1]}"])
        if cell.row == 1:
            cell.font = Font(name="Georgia", size=18, color="FFFFFF")
    sheet.merge_cells("A3:C3")
    warning = _put(sheet, "A3", "STOP  /  Aucun contact, tous canaux", drafts["A2"])
    warning.font = Font(name="Calibri", size=11, bold=True, color="8D2D29")
    warning.fill = STOP_FILL
    for col, target in zip(
        "DEFGH", ("Départ", "Cibles", "Sources", "Brouillons", "Suivi"), strict=True
    ):
        _nav(sheet, col + "3", target, target, drafts["B3"])
    _nav(sheet, "I3", "Trame de l’appel de 10 minutes →", "Appel", drafts["B3"])
    headers = (
        "N°",
        "Marque",
        "Contrôle avant contact",
        "Décideur à confirmer",
        "Profil LinkedIn ↗",
        "E-mail identifié · non vérifié",
        NOTE_HEADER,
        "Objet",
        EMAIL_HEADER,
    )
    for col, title in zip("ABCDEFGHI", headers, strict=True):
        _put(sheet, col + "4", title, drafts["D4"])

    for i, item in enumerate(selected, 5):
        sheet.row_dimensions[i].height = 230
        values = (
            item.number,
            item.brand,
            item.review,
            item.decision_maker,
            item.profile,
            item.address,
            item.note,
            item.subject,
            item.email,
        )
        # Reprendre la typographie et l’alternance de lignes des feuilles existantes.
        for col, template, value in zip("ABCDEFGHI", "ABDDDDDDD", values, strict=True):
            _put(sheet, f"{col}{i}", value, drafts[f"{template}{5 + (i - 5) % 2}"])
        brand = sheet[f"B{i}"]
        brand.hyperlink = Hyperlink(
            ref=brand.coordinate, location=f"'Brouillons'!A{item.row}", display=item.brand
        )
        if item.url:
            profile = sheet[f"E{i}"]
            profile.hyperlink = item.url
            profile.font = copy(brand.font)
        check = sheet[f"C{i}"]
        check.fill = STOP_FILL if item.stop else PatternFill("solid", fgColor="FFF4DE")
        check.font = Font(
            name="Calibri", size=11, bold=True, color="8D2D29" if item.stop else "794C0A"
        )
        if item.stop or item.excluded_mailbox:
            sheet[f"F{i}"].fill = STOP_FILL
        if item.stop:
            for col in "EGI":
                sheet[f"{col}{i}"].fill = PatternFill("solid", fgColor="FCF0EC")
    book.active.sheet_view.tabSelected = False
    book.active = sheet
    sheet.sheet_view.tabSelected = True


def prepare(source: Path) -> Path:
    """Écrire seulement la copie dérivée, dans le même dossier privé que l’original."""
    output = source.with_name(OUTPUT)
    if source.resolve() == output.resolve() or (output.exists() and source.samefile(output)):
        raise ValueError("La source doit être le classeur original, jamais la copie préparée.")
    book = load_workbook(source)
    temp = None
    try:
        if PRIORITY in book.sheetnames or book["Brouillons"].max_column != 6:
            raise ValueError("Utiliser le classeur original à six colonnes dans Brouillons.")
        records = _records(book)
        _append_drafts(book["Brouillons"], records)
        _priority(book, records)
        with NamedTemporaryFile(dir=source.parent, suffix=".xlsx", delete=False) as handle:
            temp = Path(handle.name)
        book.save(temp)
        temp.replace(output)
    finally:
        book.close()
        if temp:
            temp.unlink(missing_ok=True)
    return output


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parent
    private = root / "data" / "sav" / SOURCE
    parser = argparse.ArgumentParser(description="Après | Préparer les brouillons sans aucun envoi")
    parser.add_argument(
        "--source", type=Path, default=private if private.exists() else root / SOURCE
    )
    args = parser.parse_args(argv)
    try:
        path = prepare(args.source)
    except PermissionError:
        print("Fermer le classeur dans Excel et vérifier les droits du dossier.", file=sys.stderr)
        return 1
    except (
        OSError,
        BadZipFile,
        InvalidFileException,
        KeyError,
        AttributeError,
        TypeError,
        ValueError,
    ):
        print(
            f"Vérifier le fichier {SOURCE} d’origine (13/12/2026), ses feuilles et ses 30 lignes. "
            "Aucune copie publiée.",
            file=sys.stderr,
        )
        return 1
    print(f"Copie privée : {path}")
    print(
        "30 e-mails V1 sans prix | 20 notes LinkedIn de moins de 300 caractères | 15 dossiers lundi."
    )
    print("Respecter les exclusions. Original conservé, aucun envoi.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
