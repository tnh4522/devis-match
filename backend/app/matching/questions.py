"""Standard French clarification, conflict, and whole-box confirmation prompts."""

from __future__ import annotations

from app.catalog.models import Product
from app.matching.structured import AttributeConflict

_HEAD_LABELS_FR = {
    "CHC": "tête cylindrique à six pans creux (CHC)",
    "TH": "tête hexagonale (TH)",
    "FHC": "tête fraisée à six pans creux (FHC)",
}


def format_eur_fr(cents: int) -> str:
    euros = cents // 100
    rem = cents % 100
    if rem == 0:
        return f"{euros} € HT"
    return f"{euros},{rem:02d} € HT"


def build_pack_review_question(
    *, pack_qty: int, boxes: int, proposed: int, total_cents: int
) -> str:
    box_word = "boîte" if boxes == 1 else "boîtes"
    return (
        f"Ces vis sont vendues par boîtes de {pack_qty}. "
        f"Acceptez-vous {boxes} {box_word}, soit {proposed} pièces pour "
        f"{format_eur_fr(total_cents)} ?"
    )


def build_conflict_question(
    *, client_ref: str, conflicts: list[AttributeConflict]
) -> str:
    if len(conflicts) == 1:
        c = conflicts[0]
        if c.field == "grade":
            return (
                f"Votre référence {client_ref} correspond à l’inox {c.alias_value}, "
                f"mais votre demande indique {c.requested}. Quelle nuance devons-nous retenir ?"
            )
        if c.field == "length_mm":
            return (
                f"Votre référence {client_ref} correspond à une longueur de {c.alias_value} mm, "
                f"mais votre demande indique {c.requested} mm. "
                "Quelle longueur devons-nous retenir ?"
            )
        if c.field == "thread_mm":
            return (
                f"Votre référence {client_ref} correspond au filetage M{c.alias_value}, "
                f"mais votre demande indique M{c.requested}. Quel diamètre devons-nous retenir ?"
            )
        if c.field == "head":
            a_lbl = _HEAD_LABELS_FR.get(str(c.alias_value), str(c.alias_value))
            r_lbl = _HEAD_LABELS_FR.get(str(c.requested), str(c.requested))
            return (
                f"Votre référence {client_ref} correspond à une {a_lbl}, "
                f"mais votre demande indique une {r_lbl}. Quel type de tête devons-nous retenir ?"
            )

    parts = [f"{c.field}: {c.alias_value} (réf.) vs {c.requested} (demande)" for c in conflicts]
    joined = ", ".join(parts)
    return (
        f"Votre référence {client_ref} présente plusieurs écarts avec votre demande ({joined}). "
        "Quelles caractéristiques devons-nous retenir ?"
    )


def build_clarify_question(
    *,
    reason_code: str,
    missing_fields: list[str],
    candidates: list[Product],
) -> str:
    if reason_code == "UNIT_CONFLICT":
        return (
            "Les quantités et conditionnements indiqués sur cette ligne sont contradictoires. "
            "Pouvez-vous confirmer le nombre exact de pièces souhaité ?"
        )
    if reason_code == "MISSING_QUANTITY":
        return "Quelle quantité de pièces souhaitez-vous faire chiffrer pour cette ligne ?"
    if reason_code == "AMBIGUOUS_BOX_PACK_SIZE":
        pack_hint = (
            f" (vendu par boîtes de {candidates[0].pack_qty} dans notre catalogue)"
            if len(candidates) == 1
            else ""
        )
        return (
            f"Combien de pièces contient chaque boîte souhaitée{pack_hint} ? "
            "Pouvez-vous confirmer la quantité totale en pièces ?"
        )
    if reason_code == "BOX_PACK_MISMATCH" and len(candidates) == 1:
        return (
            f"Cet article est vendu par boîtes de {candidates[0].pack_qty} pièces. "
            "Pouvez-vous confirmer la quantité totale en pièces souhaitée ?"
        )
    if reason_code == "CONFLICTING_ATTRIBUTES":
        return (
            "Plusieurs caractéristiques contradictoires figurent sur la même ligne. "
            "Pouvez-vous préciser la spécification retenue ?"
        )
    if reason_code == "MULTIPLE_CLIENT_REFS":
        return (
            "Plusieurs références client apparaissent sur la même ligne. "
            "Pouvez-vous confirmer la référence concernée ou séparer la demande ?"
        )

    if len(missing_fields) == 1:
        field = missing_fields[0]
        if field == "grade":
            return "Souhaitez-vous de l’inox A2 ou A4 ?"
        if field == "length_mm":
            lengths = sorted({p.length_mm for p in candidates})
            opts = ", ".join(f"{x} mm" for x in lengths)
            return f"Quelle longueur souhaitez-vous ({opts}) ?"
        if field == "thread_mm":
            threads = sorted({p.thread_mm for p in candidates})
            opts = ", ".join(f"M{x}" for x in threads)
            return f"Quel diamètre de filetage souhaitez-vous ({opts}) ?"
        if field == "head":
            heads = sorted({p.head for p in candidates})
            opts = ", ".join(heads)
            return f"Quel type de tête souhaitez-vous ({opts}) ?"

    labels = {
        "head": "le type de tête",
        "thread_mm": "le diamètre",
        "length_mm": "la longueur",
        "grade": "la nuance d’inox (A2 ou A4)",
    }
    listed = ", ".join(labels.get(f, f) for f in missing_fields)
    if listed:
        return f"Pouvez-vous préciser {listed} pour identifier la référence exacte ?"
    return "Pouvez-vous préciser les caractéristiques techniques de cet article ?"
