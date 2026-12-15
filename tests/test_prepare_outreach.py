"""Maquette synthétique : ni nom de marque ni adresse issus du classeur privé."""

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.datavalidation import DataValidation

from prepare_outreach import (
    EMAIL_HEADER,
    NOTE_HEADER,
    OUTPUT,
    PRICE,
    PRIORITY,
    SOURCE,
    prepare,
)


def workbook(path):
    book = Workbook()
    book.active.title = "Départ"
    for name in ("Cibles", "Brouillons", "Suivi", "Appel", "Sources"):
        sheet = book.create_sheet(name)
        sheet["A4"] = "N°"
        sheet["A35"] = "Pied de page"
    drafts = book["Brouillons"]
    drafts.freeze_panes = "C5"
    drafts.merge_cells("A1:F1")
    drafts.auto_filter.ref = "A4:F34"
    check = DataValidation(type="list", formula1='"À vérifier,Opposition"')
    book["Suivi"].add_data_validation(check)
    check.add("C5:C34")
    for n in range(1, 31):
        brand = f"Exemple {n}"
        fact = f"Votre délai de retour est de {20 + n} jours."
        # Cibles et Sources ne suivent pas l’ordre des brouillons.
        for name in ("Cibles", "Sources", "Brouillons", "Suivi"):
            i = 35 - n if name in {"Cibles", "Sources"} else 4 + n
            sheet = book[name]
            sheet[f"A{i}"], sheet[f"B{i}"] = n, brand
            match name:
                case "Cibles":
                    sheet[f"C{i}"] = f"Contact {n}\nDirection"
                    sheet[f"D{i}"] = fact
                    sheet[f"E{i}"] = "Accueil"
                    sheet[f"F{i}"] = "Non repéré"
                    if n <= 22 and n not in (2, 10):
                        sheet[f"F{i}"] = f"Alex Profil{n}  [2]"
                        sheet[
                            f"F{i}"
                        ].hyperlink = f"https://fr.linkedin.com/in/fictional-fixture-{n}/"
                case "Sources":
                    sheet[f"C{i}"] = "SAV\nNe pas utiliser" if n == 16 else "Accueil\nÀ requalifier"
                    sheet[f"D{i}"] = f"test{n}@example.org  [3]"
                    sheet[f"D{i}"].hyperlink = f"https://example.org/preuve/{n}"
                case "Brouillons":
                    sheet[f"C{i}"] = f"Objet {n}"
                    sheet[f"D{i}"] = (
                        f"Bonjour l’équipe {brand},\n\n{fact} Qui contrôle ces cas ?\n\n"
                        f"{PRICE} Une démo de 10 minutes sur un cas fictif ?\n\nRefus par retour."
                    )
                    sheet[f"F{i}"] = "Sources"
                case "Suivi":
                    sheet[f"C{i}"] = "Opposition" if n == 5 else "À vérifier"
                    sheet[f"D{i}"] = f"=A{i}+1"
    book.save(path)


def test_enrichment_by_id_and_exclusions(tmp_path):
    original = tmp_path / SOURCE
    workbook(original)
    before = original.read_bytes()
    result = prepare(original)
    assert result == tmp_path / OUTPUT and before == original.read_bytes()
    book = load_workbook(result)
    drafts = book["Brouillons"]
    assert drafts["G4"].value == EMAIL_HEADER and drafts["H4"].value == NOTE_HEADER
    assert "A1:F1" in drafts.merged_cells and drafts.freeze_panes == "C5"
    assert drafts.auto_filter.ref == "A4:H34" and drafts["A35"].value == "Pied de page"
    assert len(book["Suivi"].data_validations.dataValidation) == 1
    assert book["Suivi"]["D7"].value == "=A7+1"
    notes = []
    for i in range(5, 35):
        src, email, note = (drafts[f"{col}{i}"].value for col in "DGH")
        assert PRICE in src and email == src.replace(PRICE + " ", "")
        assert "10 minutes" in email and "Refus par retour" in email
        if note:
            notes.append(note)
            assert len(note) < 300 and "€" not in note and f"{16 + i} jours" in note
            assert note.startswith("Bonjour Alex,") and "10 min" in note
    assert len(set(notes)) == 20
    priority = book[PRIORITY]
    numbers = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 16, 18]
    assert book.active == priority and priority.max_row == 19
    for i, n in enumerate(numbers, 5):
        assert priority[f"A{i}"].value == n and priority[f"B{i}"].value == f"Exemple {n}"
        assert priority[f"D{i}"].value == f"Contact {n}\nDirection"
        profile = priority[f"E{i}"]
        if n in {2, 10}:
            assert profile.hyperlink is None and priority[f"G{i}"].value is None
        else:
            assert profile.value == f"Alex Profil{n}"
            assert profile.hyperlink.target == book["Cibles"][f"F{35 - n}"].hyperlink.target
        assert priority[f"F{i}"].value == f"test{n}@example.org" and not priority[f"F{i}"].hyperlink
        assert priority[f"G{i}"].value == drafts[f"H{n + 4}"].value
        assert priority[f"I{i}"].value == drafts[f"G{n + 4}"].value
        review = priority[f"C{i}"].value
        assert review.startswith("STOP") == (n in {1, 3, 5, 7, 10, 13, 18})
        if n == 16:
            assert "SAV : ne pas utiliser" in review
    book.close()
    # Une nouvelle exécution part de l’original, pas de la copie précédente.
    assert prepare(original) == result and before == original.read_bytes()
    with pytest.raises(ValueError):
        prepare(result)


@pytest.mark.parametrize("problem", ["tarif", "identifiant", "profil", "longueur"])
def test_invalid_source_keeps_previous_copy(tmp_path, problem):
    original = tmp_path / SOURCE
    workbook(original)
    book = load_workbook(original)
    if problem == "tarif":
        book["Brouillons"]["D5"] = "Prix différent"
    if problem == "identifiant":
        book["Sources"]["A6"] = 30
    if problem == "profil":
        book["Cibles"]["F34"].hyperlink = "https://example.org/in/invalid/"
    if problem == "longueur":
        old = book["Brouillons"]["D5"].value
        book["Brouillons"]["D5"] = old.replace("Qui", "Vraiment " * 50 + "qui")
    book.save(original)
    previous = tmp_path / OUTPUT
    previous.write_bytes(b"previous")
    with pytest.raises(ValueError):
        prepare(original)
    assert previous.read_bytes() == b"previous"
