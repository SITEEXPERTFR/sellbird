"""Prepare reviewed public evidence in a dedicated, paused Sellbird workspace.

A name on a company page is a routing lead, never the owner of a shared inbox.
This module has no email provider, enrichment service or background agent.
"""

import argparse
import asyncio
import re
from pathlib import Path
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    TypeAdapter,
    ValidationError,
    field_validator,
)

from sellbird.collectors.people import title_matches
from sellbird.config import (
    SellbirdConfig,
    compliance_footer_lines,
    live_do_not_contact,
    load_config,
)
from sellbird.gate import EMAIL_RE, do_not_contact_domain_match, do_not_contact_match
from sellbird.models.campaign import Campaign, EmailStep
from sellbird.models.company import Company
from sellbird.models.prospect import COMPANY_INBOX_SOURCE, Prospect
from sellbird.state import StateManager


class Lead(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)
    priorite: int = Field(ge=1)
    marque: str
    secteur: str
    site: HttpUrl
    indice_shopify: str
    preuve_shopify: HttpUrl
    fait: str
    preuve_sav: HttpUrl
    email: str
    canal: Literal["Accueil", "Commercial", "Partenariats", "SAV", "Boutique"]
    preuve_contact: HttpUrl
    cible: str
    preuve_cible: HttpUrl | None = None
    page_pro: HttpUrl | None = None
    vigilance: str | None = None
    objet: str = Field(max_length=90)
    question: str

    @field_validator(
        "site",
        "preuve_shopify",
        "preuve_sav",
        "preuve_contact",
        "preuve_cible",
        "page_pro",
        mode="before",
    )
    @classmethod
    def citation(cls, value):
        if not value:
            return None
        match = re.fullmatch(r"\[\d+\]\((https://\S+)\)", value)
        return match[1] if match else value

    @field_validator("email")
    @classmethod
    def mailbox(cls, value):
        if not EMAIL_RE.fullmatch(value):
            raise ValueError("Adresse invalide")
        return value.lower()

    @field_validator("objet", "marque", "fait", "question")
    @classmethod
    def single_line(cls, value):
        if any(c in value for c in ("\r", "\n", "{{", "}}")):
            raise ValueError("Ligne ou variable inattendue")
        return value

    @property
    def reference_only(self) -> bool:
        return self.canal in {"SAV", "Boutique"}

    def company(self) -> Company:
        target = (
            f"{self.cible} · {self.preuve_cible}"
            if self.preuve_cible
            else "Responsable e-commerce à identifier"
        )
        notes = [
            f"SAV : {self.fait} {self.preuve_sav}",
            f"Indice Shopify à confirmer : {self.indice_shopify} · {self.preuve_shopify}",
            f"Interlocuteur à confirmer : {target}",
            "Volume et temps manuel inconnus. Vérifier le canal professionnel avant tout contact.",
        ]
        if self.reference_only:
            notes.append("Adresse de service exclue de la prospection. Trouver un autre canal.")
        if self.page_pro:
            notes.append(f"Page entreprise : {self.page_pro}")
        if self.vigilance:
            notes.append(self.vigilance)
        # Do not pass a historical agency reference off as a detected live stack.
        return Company(
            name=self.marque,
            domain=self.site.host.removeprefix("www."),
            website=str(self.site),
            description=self.fait,
            industry=self.secteur,
            location="France",
            source="web_search",
            source_url=str(self.preuve_sav),
            notes="\n".join(notes),
            signals=[
                {
                    "type": "indice_shopify",
                    "detail": self.indice_shopify,
                    "url": str(self.preuve_shopify),
                }
            ],
        )

    def inbox(self, company: Company) -> Prospect:
        # 'lost' is Sellbird's not-relevant *contact*, not a refusal by the brand.
        usage = "ne pas démarcher" if self.reference_only else "usage pro à vérifier"
        return Prospect(
            company_id=company.id,
            company=self.marque,
            industry=self.secteur,
            source=COMPANY_INBOX_SOURCE,
            source_url=str(self.preuve_contact),
            email=self.email,
            email_status="",
            email_verified=False,
            status="lost" if self.reference_only else "new",
            title=f"Boîte publiée · {self.canal} · {usage}",
            personalization_notes=company.notes,
        )

    def observations(self, company_id: str, config: SellbirdConfig) -> list[dict]:
        """Feed the company register's ICP scoring without assigning a person an email."""
        if not self.preuve_cible:
            return []
        name, _, title = self.cible.partition(" · ")
        codes = ["CONTACT_FOUND"]
        if title and title_matches(title, config.icp.titles):
            codes.append("DECISION_MAKER_TITLE")
        return [
            {
                "company_id": company_id,
                "collector": "recherche_sav",
                "signal_code": code,
                "value_text": f"{name} — {title}",
                "evidence_url": str(self.preuve_cible),
                "confidence": 0.5,
            }
            for code in codes
        ]

    def draft(self, config: SellbirdConfig) -> EmailStep:
        footer = "\n".join(compliance_footer_lines(config))
        signature = " · ".join(v for v in (config.persona.name, config.persona.company) if v)
        body = "\n\n".join(
            line
            for line in (
                f"Bonjour l’équipe {self.marque},",
                self.fait + " " + self.question,
                (
                    "Pour éviter de chercher dans plusieurs outils, je propose un tableau qui signale les "
                    "commandes sans suivi, les colis bloqués et les retours en attente. Shopify reste en "
                    "lecture seule. Aucun remboursement automatique."
                ),
                (
                    "Le pilote est à 1 500 € sur devis, avec une installation en 3 à 5 jours. "
                    "Je peux vous le montrer en 10 minutes sur des commandes fictives."
                ),
                signature,
                footer,
            )
            if line
        )
        return EmailStep(step=1, subject=self.objet, body=body)


async def prepare(state: StateManager, config: SellbirdConfig, leads: list[Lead]) -> int:
    """Add only new leads. Never modify existing contacts or the sending settings."""
    if (
        not await state.get_setting("sending_paused")
        or not config.channels.email.require_approval
        or config.channels.email.enabled
        or config.channels.linkedin.enabled
    ):
        raise ValueError("Mettre en pause, désactiver les canaux et activer l’approbation manuelle.")
    # Keep unconfirmed signals in the reviewed notes only; never change the
    # operator's signal preferences or run a collector during import.
    confirmed = await state.confirmed_signal_codes()
    imported = 0
    for lead in sorted(leads, key=lambda item: item.priorite):
        company = lead.company()
        domain = company.domain
        blocked = live_do_not_contact(config)
        if (
            do_not_contact_domain_match(domain, blocked)
            or do_not_contact_match(lead.email, blocked)
            or await state.suppressed_among([lead.email, domain])
            or await state.get_company_by_domain(domain)
            or await state.get_prospect_by_email(lead.email)
        ):
            continue
        company.id = await state.add_company(company)
        prospect_id = await state.add_prospect(lead.inbox(company))
        observations = lead.observations(company.id, config)
        await state.add_observations([o for o in observations if o["signal_code"] in confirmed])
        await state.add_campaign(
            Campaign(
                id="",
                name=f"SAV · {lead.priorite:02d} · {lead.marque}",
                status="paused",
                # A template for the future decision maker, not the support desk.
                prospect_ids=[] if lead.reference_only else [prospect_id],
                sequence=[lead.draft(config)],
            )
        )
        imported += 1
    return imported


async def main():
    parser = argparse.ArgumentParser(description="Préparer les pistes SAV dans Sellbird sans envoi")
    parser.add_argument("fichier", type=Path, help="Tableau JSON privé, une fiche sourcée par boutique")
    args = parser.parse_args()
    try:
        leads = TypeAdapter(list[Lead]).validate_json(args.fichier.read_bytes())
    except (OSError, ValidationError):
        parser.error("Fichier illisible ou fiche incomplète. Vérifier les coordonnées et les sources.")
    state = StateManager()
    await state.init_db()
    try:
        added = await prepare(state, load_config(), leads)
    except ValueError as exc:
        parser.error(str(exc))
    print(
        f"{added} nouvelle(s) fiche(s) et campagne(s) en pause. "
        f"{len(leads) - added} doublon(s) ou exclusion(s). Aucun envoi."
    )


if __name__ == "__main__":
    asyncio.run(main())
