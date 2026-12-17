"""Notes de chantier (texte libre, mémo vocal transcrit) -> fiche de pré-devis.

Deux extracteurs, même format de sortie (« faits ») :
  - LLM (si clé) : comprend le langage libre, les abréviations, l'oral ;
  - règles (repli, toujours disponible) : mots-clés + regex, couvre les cas courants.

Dans les deux cas, le CHIFFRAGE et la TVA sont faits par domaine.regles.Moteur,
jamais par le LLM. La fiche reste au statut « brouillon » tant que Bruno ne l'a pas validée.
"""
from __future__ import annotations

import re

from etl.parsers import cle
from extract import llm

# ------------------------------------------------------------------ vocabulaire -> libellé de Bruno
# (motif de reconnaissance, libellé produit_bruno). L'ordre compte : le plus spécifique d'abord.
MOTIFS = [
    (r"baies?\b", "Baie coulissante alu 240"),
    (r"portes?[- ]fen[eê]tres?|\bPF\b", "Porte-fenêtre PVC"),
    (r"portes? d'?\s?entr[ée]e|\bPE\b", "Porte d'entrée alu"),
    (r"\bVR\b|volets? roulants?", "Volet roulant électrique"),
    (r"volets? battants?", "Volet battant bois"),
    (r"fen[eê]?t?r?e?s?\b[^,+]*\bbois", "Fenêtre bois 2 vantaux"),
    (r"fen[eê]?t?r?e?s?\b[^,+]*\balu", "Fenêtre alu 1 vantail"),
    (r"fen[eê]?t?r?e?s?\b[^,+]*\bpvc", "Fenêtre PVC 2 vantaux"),
]

SYSTEM = (
    "Tu aides un menuisier RGE à transformer ses notes de chantier en données structurées. "
    "Réponds UNIQUEMENT en JSON. N'invente rien : ce qui n'est pas écrit vaut null. "
    "Ne calcule AUCUN prix ni taux de TVA."
)


def prompt(texte: str, libelles: list[str], clients: list[str]) -> str:
    return (
        f"Produits possibles (utilise EXACTEMENT ces libellés, sinon 'AUTRE: <description>') : {libelles}\n"
        f"Clients connus : {clients}\n\n"
        "Format JSON exact :\n"
        '{"client_nom": str|null, '
        '"lignes": [{"libelle": str, "quantite": int|null, "precisions": str|null}], '
        '"faits": {"type_local": "habitation"|"professionnel"|"collectivite"|"mixte"|null, '
        '"logement_plus_2_ans": bool|null, "etage_sans_ascenseur": bool, "depose_totale": bool, '
        '"hyper_centre": bool}, '
        '"questions": [str]  (points flous à éclaircir avec le client)}\n\n'
        f"Note :\n{texte}"
    )


# ------------------------------------------------------------------ extracteur par règles (repli)
def _segments(texte: str) -> list[str]:
    return [s.strip() for s in re.split(r"[\n,+;]|(?<=\w)\s+et\s+(?:puis\s+)?", texte) if s.strip()]


def extraire_regles(texte: str, clients: list[str], type_client: dict[str, str]) -> dict:
    t = texte.split("]", 1)[-1] if texte.lstrip().startswith("[") else texte   # retire le bandeau « fictif »
    lignes, questions = [], []
    for seg in _segments(t):
        for motif, lib in MOTIFS:
            m = re.search(motif, seg, re.I)
            if not m:
                continue
            avant = seg[:m.start()]
            q = re.search(r"(\d{1,3})\s*(?:x\s*)?$", avant)
            mot = m.group(0).split()[0]
            if q:
                qte, prec = int(q.group(1)), None
            elif mot.lower().endswith("s") and not mot.lower().endswith("ss"):
                qte, prec = None, "quantité non précisée (pluriel)"
            else:
                qte, prec = 1, "quantité 1 supposée"
            lignes.append(dict(libelle=lib, quantite=qte, precisions=prec))
            break
        if "?" in seg:
            questions.append(seg.strip(' "'))
    bas = t.lower()
    habitation = re.search(r"maison|appart|logement|salon|cuisine|chambre", bas)
    pro = re.search(r"local commercial|bureau|commerce|boutique", bas)
    annee = re.search(r"(?:maison|immeuble|construit\w*)\s+(?:de\s+|en\s+)?(1[89]\d\d|20\d\d)", bas)
    client_nom = next((c for c in clients if any(w in bas for w in cle(c).split() if len(w) > 3)), None)
    type_local = "mixte" if habitation and pro else "professionnel" if pro else "habitation" if habitation else None
    if type_local is None and client_nom:
        tc = type_client.get(client_nom)
        type_local = {"particulier": "habitation"}.get(tc, tc)
        if tc == "particulier":
            questions.append("type de local supposé : habitation (client particulier)")
    plus_2_ans = (2026 - int(annee.group(1)) > 2) if annee else (True if "ancien" in bas else None)
    if plus_2_ans is None:
        questions.append("âge du logement (> 2 ans ?) nécessaire pour la TVA réduite")
    etage = re.search(r"(\d+)\s*(?:e|è|ème)\s*étage", bas)
    faits = dict(
        type_local=type_local, logement_plus_2_ans=plus_2_ans,
        etage_sans_ascenseur=bool(re.search(r"sans\s+asc", bas) and (not etage or int(etage.group(1)) >= 2)),
        depose_totale=bool(re.search(r"d[ée]pose", bas) and not re.search(r"(pas|sans) de d[ée]pose", bas)),
        hyper_centre=bool(re.search(r"hyper.?centre|centre.?ville|\babf\b|pi[ée]ton", bas)),
    )
    if re.search(r"budget", bas):
        b = re.search(r"budget[^\d]*(\d[\d\s]*)", bas)
        questions.append(f"budget annoncé par le client : {b.group(1).strip()} €" if b else "budget évoqué")
    if re.search(r"acc[eè]s", bas) and not faits["hyper_centre"]:
        questions.append("accès difficile noté : vérifier si une majoration s'applique")
    return dict(client_nom=client_nom, lignes=lignes, faits=faits, questions=questions)


def extraire(texte: str, libelles: list[str], clients: list[str], type_client: dict[str, str]) -> tuple[dict, str]:
    if llm.disponible():
        try:
            data = llm.complete_json(SYSTEM, prompt(texte, libelles, clients), tache="note_chantier")
            data.setdefault("faits", {})
            if not isinstance(data["faits"], dict) or not isinstance(data.get("lignes", []), list):
                raise ValueError("format inattendu")
            data["lignes"] = [l for l in data.get("lignes", []) if isinstance(l, dict)]
            for k in ("etage_sans_ascenseur", "depose_totale", "hyper_centre"):
                data["faits"][k] = bool(data["faits"].get(k))
        except Exception as e:  # noqa: BLE001
            print(f"  [LLM] note : {e} -> repli sur la lecture par règles")
            return extraire_regles(texte, clients, type_client), "regles"
        data.setdefault("questions", [])
        for l in data.get("lignes", []):           # garde-fou : libellé hors catalogue -> signalé
            if l.get("libelle") not in libelles:
                data["questions"].append(f"produit hors tarifs : {l.get('libelle')}")
        data["lignes"] = [l for l in data.get("lignes", []) if l.get("libelle") in libelles]
        return data, "llm"
    return extraire_regles(texte, clients, type_client), "regles"
