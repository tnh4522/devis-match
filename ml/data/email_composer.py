"""Compose multi-line realistic French B2B emails with per-line intent labels.

Template structures (greetings, subjects, closings, signatures, disclaimers) are
partitioned by split so `dev_synth` and `test_synth_ood` evaluate generalization
on unseen email boilerplate. Zero LLM APIs are used.
"""

from __future__ import annotations

import random

from ml.data.lexicons import CUSTOMERS, sample_distractor
from ml.schema import EmailExample, EmailLineRecord, RfqExample

SUBJECTS_BY_SPLIT: dict[str, tuple[str, ...]] = {
    "train_synth": (
        "Objet : Demande de devis visserie",
        "Objet : Consultation urgente - chantier {city}",
        "Objet : Chiffrage pièces inox - affaire {num}",
        "TR: Demande de prix {city} {cp}",
        "RE: Cotation réappro atelier",
        "Objet : Besoin boulonnerie semaine {wk}",
    ),
    "dev_synth": (
        "Objet : Demande de tarif arrêt technique {city}",
        "Objet : Offre de prix à établir - dossier {num}",
        "RE: Urgence maintenance {city}",
    ),
    "test_synth_ood": (
        "Objet : Appel d'offres fournitures inox {num}",
        "Objet : Consultation annuelle site {city} ({cp})",
        "FWD: Devis rapide souhaité S{wk}",
    ),
}

GREETINGS_BY_SPLIT: dict[str, tuple[str, ...]] = {
    "train_synth": (
        "Bonjour,",
        "Bonjour à tous,",
        "Madame, Monsieur,",
        "Bonjour {first},",
        "Bonsoir,",
    ),
    "dev_synth": (
        "Salut l'équipe,",
        "Bonjour le service commercial,",
        "Bonjour chers partenaires,",
    ),
    "test_synth_ood": (
        "Hello,",
        "Bonjour à toute l'équipe ADV,",
        "Messieurs,",
    ),
}

INTROS_BY_SPLIT: dict[str, tuple[str, ...]] = {
    "train_synth": (
        "Merci de bien vouloir nous chiffrer les références ci-dessous :",
        "Suite à notre appel, voici notre besoin pour le {distractor} :",
        "Pouvez-vous nous envoyer votre meilleure offre pour :",
        "Vous trouverez ci-après la liste des articles à coter :",
    ),
    "dev_synth": (
        "Nous préparons un chantier et aurions besoin d'un tarif ({distractor}) :",
        "Pourriez-vous établir un devis pour les postes suivants :",
    ),
    "test_synth_ood": (
        "Dans le cadre de notre réapprovisionnement mensuel, merci d'estimer :",
        "Merci de chiffrer rapidement les lignes suivantes — {distractor} :",
    ),
}

CLOSINGS_BY_SPLIT: dict[str, tuple[str, ...]] = {
    "train_synth": (
        "Dans l'attente de votre retour, cordialement.",
        "Merci d'avance pour votre réactivité.",
        "Bien cordialement,",
        "Cordialement,",
        "Bonne journée,",
    ),
    "dev_synth": (
        "Merci par avance et belle journée,",
        "Sincères salutations,",
        "Je reste à votre disposition pour toute précision.",
    ),
    "test_synth_ood": (
        "Au plaisir de vous lire rapidement,",
        "Respectueusement,",
        "Excellente fin de journée,",
    ),
}

FIRST_NAMES = ("Jean", "Claire", "Marc", "Sophie", "Luc", "Nadia", "Thomas", "Julie", "Camille")
LAST_NAMES = ("Dupont", "Martin", "Bernard", "Petit", "Robert", "Richard", "Moreau", "Laurent")
ROLES = (
    "Responsable Achats",
    "Chargé d'affaires",
    "Technicien Maintenance",
    "Acheteur Industriel",
    "Chef d'atelier",
)
CITIES = (
    ("Lyon", "69003"),
    ("Lille", "59000"),
    ("Marseille", "13008"),
    ("Nantes", "44000"),
    ("Grenoble", "38100"),
    ("Toulouse", "31200"),
)
DISCLAIMERS = (
    "Ce message et ses pièces jointes sont strictement confidentiels.",
    "Merci de ne pas imprimer cet e-mail si cela n'est pas nécessaire.",
    "SIRET {siret} - TVA FR{tva} - RCS {city}",
)


def compose_emails(
    split: str,
    count: int,
    seed: int,
    item_pool: list[RfqExample],
) -> list[EmailExample]:
    """Build `count` realistic multi-line French emails from `item_pool`."""
    if not item_pool:
        raise ValueError("item_pool must be non-empty")
    rng = random.Random(seed)
    emails: list[EmailExample] = []

    for i in range(1, count + 1):
        city, cp = rng.choice(CITIES)
        num = rng.randint(1000, 9999)
        wk = rng.randint(1, 52)
        first = rng.choice(FIRST_NAMES)
        last = rng.choice(LAST_NAMES)
        role = rng.choice(ROLES)
        customer_id = rng.choice(CUSTOMERS)

        lines: list[EmailLineRecord] = []

        def _push(
            text: str,
            intent: str,
            ref_id: str | None = None,
            *,
            _buf: list[EmailLineRecord] = lines,
        ) -> None:
            cleaned = text.strip()
            if not cleaned:
                return
            _buf.append(
                EmailLineRecord(
                    line_no=len(_buf) + 1,
                    text=cleaned,
                    intent=intent,  # type: ignore[arg-type]
                    rfq_example_id=ref_id,
                )
            )

        if rng.random() < 0.75:
            subj = rng.choice(SUBJECTS_BY_SPLIT[split]).format(city=city, cp=cp, num=num, wk=wk)
            _push(subj, "CONTEXT_META")

        if rng.random() < 0.9:
            greet = rng.choice(GREETINGS_BY_SPLIT[split]).format(first=rng.choice(FIRST_NAMES))
            _push(greet, "NON_ITEM_NOISE")

        if rng.random() < 0.85:
            intro = rng.choice(INTROS_BY_SPLIT[split]).format(distractor=sample_distractor(rng))
            _push(intro, "CONTEXT_META" if rng.random() < 0.5 else "NON_ITEM_NOISE")

        n_items = rng.randint(1, 6)
        chosen_items = rng.sample(item_pool, k=min(n_items, len(item_pool)))
        prefix_style = rng.choice(("bare", "dash", "bullet", "numbered"))
        for k, item in enumerate(chosen_items, start=1):
            body = item.text.lstrip("-•*— ").strip()
            if prefix_style == "dash":
                body = f"- {body}"
            elif prefix_style == "bullet":
                body = f"• {body}"
            elif prefix_style == "numbered":
                body = f"{k}. {body}"
            _push(body, "ITEM_LINE", ref_id=item.id)

        if rng.random() < 0.5:
            note = rng.choice(
                (
                    f"Adresse de livraison : 12 rue de l'Industrie, {cp} {city}.",
                    f"Merci de préciser le délai et les frais de port ({sample_distractor(rng)}).",
                    f"Référence chantier à reporter sur le devis : CH-{num}.",
                    "Paiement habituel à 30 jours fin de mois.",
                )
            )
            _push(note, "CONTEXT_META")

        if rng.random() < 0.9:
            _push(rng.choice(CLOSINGS_BY_SPLIT[split]), "NON_ITEM_NOISE")

        if rng.random() < 0.85:
            _push(f"{first} {last}", "NON_ITEM_NOISE")
            if rng.random() < 0.7:
                _push(f"{role} — Atelier {city}", "NON_ITEM_NOISE")
            if rng.random() < 0.75:
                a, b, c, d = (rng.randint(10, 99) for _ in range(4))
                _push(
                    f"Tél : 06 {a} {b} {c} {d} | {first.lower()}.{last.lower()}@example.fr",
                    "NON_ITEM_NOISE",
                )

        if rng.random() < 0.45:
            siret = (
                f"{rng.randint(100, 999)} {rng.randint(100, 999)} "
                f"{rng.randint(100, 999)} 000{rng.randint(10, 99)}"
            )
            tva = f"{rng.randint(10, 99)}{rng.randint(100000000, 999999999)}"
            disc = rng.choice(DISCLAIMERS).format(siret=siret, tva=tva, city=city)
            _push(disc, "NON_ITEM_NOISE")

        emails.append(
            EmailExample(
                id=f"EM-{split[:2].upper()}-{i:05d}",
                split=split,
                template_family_id=f"email_{split[:2]}_{(i % 5) + 1:02d}",
                customer_id=customer_id,
                lines=lines,
            )
        )

    return emails
