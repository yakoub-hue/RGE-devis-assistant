"""Moteur de règles RGE / TVA / majorations : explicite, déterministe, testé.

Principe (garde-fou n°1 du projet) : un LLM peut *extraire* des faits d'un texte,
mais il ne décide JAMAIS d'un taux de TVA ni d'un prix. Ces décisions sont prises
ici, à partir de la table `regle` du référentiel, et chaque décision cite le code
de la règle appliquée pour être auditable (et visible dans le graphe).

Les seuils ne sont pas codés en dur : ils sont lus dans `regle.seuil`
('<= 1.30 W/m²K', 'Delta R > 0.22 m²K/W'...). Si le référentiel change, le moteur suit.
"""
from __future__ import annotations

import operator
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal


def euros(x: float) -> float:
    """Arrondi comptable au centime (demi supérieur), sans les pièges du float : 79.915 -> 79.92."""
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

# ------------------------------------------------------------------ catégorie produit -> règle d'éligibilité
REGLE_PAR_CATEGORIE = {
    "Fenêtres Alu": "RGE-FEN-01",
    "Fenêtres PVC": "RGE-FEN-01",
    "Fenêtres Bois": "RGE-FEN-01",
    "Baies Vitrées": "RGE-BAIE-02",
    "Portes d'entrée": "RGE-PORTE-03",
    "Volets Roulants": "RGE-VOLET-04",
    "Volets Battants": "RGE-VOLET-04",
}
CATEGORIES_AGENCEMENT = {"Agencement sur mesure"}
TVA_RGE, TVA_RENO, TVA_NORMALE = "RGE", "TVA-RENO-STD-05", "TVA-NEUF-AGENC-06"
MAJORATIONS = {  # fait du chantier -> code de règle
    "depose_totale": "MAJ-CHNT-DEPOSE-07",
    "etage_sans_ascenseur": "MAJ-CHNT-ACCES-08",
    "hyper_centre": "MAJ-CHNT-CENTRE-09",
}

_OPS = {"<=": operator.le, ">=": operator.ge, "<": operator.lt, ">": operator.gt}
_RE_SEUIL = re.compile(r"(<=|>=|<|>)\s*([\d.,]+)")


def parse_seuil(seuil: str | None):
    """'<= 1.30 W/m²K' -> ('<=', 1.3) ; 'Delta R > 0.22 m²K/W' -> ('>', 0.22) ; 'N/A' -> None."""
    if not seuil:
        return None
    m = _RE_SEUIL.search(seuil)
    if not m:
        return None
    return m.group(1), float(m.group(2).replace(",", "."))


@dataclass
class Decision:
    """Résultat d'une règle : valeur + code de la règle + justification lisible."""
    valeur: object
    regle: str | None
    raison: str


@dataclass
class Contexte:
    """Faits du chantier. None = inconnu (le moteur le signale au lieu de supposer)."""
    type_local: str | None = None          # habitation / professionnel / collectivite / mixte
    logement_plus_2_ans: bool | None = None
    etage_sans_ascenseur: bool = False
    depose_totale: bool = False
    hyper_centre: bool = False
    attestation_tva: bool | None = None

    @classmethod
    def depuis(cls, d: dict | None) -> "Contexte":
        d = d or {}
        return cls(**{k: d.get(k, getattr(cls, k, None)) for k in cls.__dataclass_fields__})


@dataclass
class Moteur:
    regles: dict[str, dict]                     # code -> ligne de la table regle
    produits: dict[str, dict]                   # ref -> ligne de la table produit
    tarifs_bruno: dict[str, dict] = field(default_factory=dict)  # libellé -> ligne produit_bruno

    # -------------------------------------------------------------- éligibilité RGE d'un produit
    def eligibilite(self, ref: str | None) -> Decision:
        if not ref or ref not in self.produits:
            return Decision(False, None, "produit absent du référentiel : performance thermique non justifiable")
        p = self.produits[ref]
        if p["categorie"] in CATEGORIES_AGENCEMENT:
            return Decision(False, TVA_NORMALE, "agencement mobilier : taux normal")
        code = REGLE_PAR_CATEGORIE.get(p["categorie"])
        if code is None or code not in self.regles:
            return Decision(False, None, f"catégorie « {p['categorie']} » sans règle RGE")
        seuil = parse_seuil(self.regles[code]["seuil"])
        if seuil is None or p.get("uw") is None:
            return Decision(False, code, "performance thermique non renseignée")
        op, val = seuil
        ok = _OPS[op](p["uw"], val)
        grandeur = "Delta R" if code == "RGE-VOLET-04" else ("Ud" if code == "RGE-PORTE-03" else "Uw")
        return Decision(ok, code, f"{grandeur} = {p['uw']} {'respecte' if ok else 'ne respecte pas'} le seuil {op} {val}")

    # -------------------------------------------------------------- taux de TVA d'une ligne
    def tva_ligne(self, ref: str | None, ctx: Contexte) -> Decision:
        p = self.produits.get(ref or "")
        if p and p["categorie"] in CATEGORIES_AGENCEMENT:
            return Decision(20.0, TVA_NORMALE, "agencement sur mesure : TVA 20 %")
        if ctx.type_local == "mixte":
            return Decision(None, None, "à vérifier : bâtiment mixte, ventiler habitation (taux réduit) / local pro (20 %)")
        if ctx.type_local in ("professionnel", "collectivite"):
            return Decision(20.0, TVA_NORMALE, "locaux non affectés à l'habitation : TVA 20 %")
        if ctx.logement_plus_2_ans is False:
            return Decision(20.0, TVA_NORMALE, "logement de moins de 2 ans : TVA 20 %")
        if ctx.type_local is None or ctx.logement_plus_2_ans is None:
            return Decision(None, None, "à vérifier : type de local ou âge du logement inconnu")
        elig = self.eligibilite(ref)
        if elig.valeur:
            raison = f"éligible RGE ({elig.raison})"
            if ctx.attestation_tva is not True:
                raison += " ; attestation client à obtenir"
            return Decision(5.5, elig.regle, raison)
        return Decision(10.0, TVA_RENO, f"rénovation non RGE ({elig.raison})")

    # -------------------------------------------------------------- majorations de main-d'œuvre
    def majorations(self, ctx: Contexte) -> list[Decision]:
        out = []
        for fait, code in MAJORATIONS.items():
            if getattr(ctx, fait) and code in self.regles:
                r = self.regles[code]
                out.append(Decision(r["majoration_pose_pct"], code, r["categorie"]))
        return out

    # -------------------------------------------------------------- chiffrage d'un pré-devis
    def chiffrer(self, lignes: list[dict], ctx: Contexte) -> dict:
        """lignes = [{'libelle': 'Fenêtre PVC 2 vantaux', 'quantite': 4}, ...] (vocabulaire de Bruno).

        Fourniture = prix de vente des « tarifs perso » de Bruno ; pose = temps de pose
        du référentiel × taux horaire × (1 + majorations). Tout reste un brouillon à valider.
        """
        majs = self.majorations(ctx)
        coef_mo = 1 + sum(m.valeur for m in majs) / 100
        res, alertes = [], []
        for l in lignes:
            lib, qte = l["libelle"], l.get("quantite")
            tb = self.tarifs_bruno.get(lib)
            ref = tb.get("ref_produit") if tb else None
            p = self.produits.get(ref or "")
            pu = tb.get("prix_vente_ht") if tb else None
            if tb is None:
                alertes.append(f"« {lib} » absent des tarifs de Bruno : prix à saisir")
            elif tb.get("a_valider"):
                alertes.append(f"correspondance « {lib} » → {ref or 'aucune'} à valider par Bruno")
            if qte is None:
                alertes.append(f"quantité inconnue pour « {lib} »")
            heures = round(p["temps_pose_h"] * coef_mo, 2) if p else None
            mo = round(heures * p["taux_horaire_pose_ht"], 2) if p else None
            tva = self.tva_ligne(ref, ctx)
            q = qte or 0
            res.append(dict(libelle=lib, ref_produit=ref, quantite=qte, pu_fourniture_ht=pu,
                            heures_pose_unitaires=heures, pu_pose_ht=mo,
                            total_ht=euros(q * ((pu or 0) + (mo or 0))),
                            tva_pct=tva.valeur, regle_tva=tva.regle, raison_tva=tva.raison))
        total_ht = euros(sum(r["total_ht"] for r in res))
        total_tva = euros(sum(euros(r["total_ht"] * (r["tva_pct"] or 0) / 100) for r in res))
        if any(r["tva_pct"] is None for r in res):
            alertes.append("TVA non déterminée sur au moins une ligne : compléter le contexte du chantier")
        if any(r["tva_pct"] == 5.5 for r in res) and ctx.attestation_tva is not True:
            alertes.append("TVA 5,5 % : attestation du client + mention RGE obligatoires sur le devis")
        mentions = sorted({self.regles[r["regle_tva"]]["mention_devis"] for r in res
                           if r["regle_tva"] in self.regles and r["tva_pct"] == 5.5})
        return dict(lignes=res, majorations=[m.__dict__ for m in majs], total_ht=total_ht,
                    total_tva=total_tva, total_ttc=euros(total_ht + total_tva),
                    mentions_obligatoires=mentions, alertes=alertes)

    # -------------------------------------------------------------- contrôle d'un devis existant
    def controler_devis(self, d: dict, libelles: list[str], type_client: str) -> list[Decision]:
        """Renvoie les règles enfreintes par un devis du suivi (valeur = message)."""
        out, tva = [], d.get("tva_pct")
        if tva is None:
            return [Decision("taux de TVA absent : impossible de contrôler", None, "manquant")]
        if type_client in ("professionnel", "collectivite") and tva < 20:
            out.append(Decision(f"TVA {tva} % pour un client {type_client} : le taux réduit est réservé "
                                "aux locaux d'habitation (à justifier ou corriger)", TVA_NORMALE, "metier"))
        if tva == 5.5:
            if not d.get("mention_rge"):
                out.append(Decision("TVA 5,5 % sans mention RGE sur le devis", "RGE-FEN-01", "mention"))
            for lib in libelles:
                ref = (self.tarifs_bruno.get(lib) or {}).get("ref_produit")
                e = self.eligibilite(ref)
                if not e.valeur:
                    out.append(Decision(f"« {lib} » à 5,5 % alors que non éligible : {e.raison}",
                                        e.regle or TVA_RENO, "eligibilite"))
        return out


def charger_moteur(cx) -> Moteur:
    """Construit le moteur depuis une connexion SQLAlchemy (tables regle, produit, produit_bruno)."""
    from sqlalchemy import select

    from db.schema import produit, produit_bruno, regle
    return Moteur(
        regles={r["code"]: dict(r) for r in cx.execute(select(regle)).mappings()},
        produits={r["ref"]: dict(r) for r in cx.execute(select(produit)).mappings()},
        tarifs_bruno={r["libelle"]: dict(r) for r in cx.execute(select(produit_bruno)).mappings()},
    )
