"""Agent « pré-devis » : le LLM appelle des OUTILS (catalogue, règle TVA, chiffrage) au lieu d'inventer.

Boucle classique d'agent à outils, bornée :
  1. le LLM lit la note de chantier ;
  2. il interroge le catalogue de Bruno et le moteur de règles via des outils ;
  3. il termine en appelant `soumettre_pre_devis` avec les faits et les lignes retenus.

Garde-fous :
- le chiffrage final est TOUJOURS refait par le code (domaine.regles.Moteur.chiffrer) : ce que le LLM
  « croit » d'un prix ou d'un taux n'est jamais stocké ;
- libellés hors catalogue refusés ; nombre de tours limité ;
- la fiche reste au statut « brouillon » jusqu'à la validation de Bruno (humain dans la boucle) ;
- la trace des appels d'outils est conservée avec le pré-devis (auditabilité).
"""
from __future__ import annotations

import json

from domaine.regles import Contexte, Moteur
from extract import llm

MAX_TOURS = 8

SYSTEM = (
    "Tu es l'assistant de Bruno, menuisier RGE. À partir d'une note de chantier, prépare un pré-devis. "
    "Utilise les outils : `catalogue` pour connaître les produits (utilise EXACTEMENT leurs libellés), "
    "`regle_tva` pour vérifier le taux d'un produit selon les faits du chantier, `chiffrer` pour voir le total. "
    "N'invente aucun fait : ce qui n'est pas dans la note vaut null et devient une question pour le client. "
    "Termine OBLIGATOIREMENT en appelant `soumettre_pre_devis`."
)

_FAITS = {
    "type": "object",
    "properties": {
        "type_local": {"type": ["string", "null"], "enum": ["habitation", "professionnel", "collectivite", "mixte", None]},
        "logement_plus_2_ans": {"type": ["boolean", "null"]},
        "etage_sans_ascenseur": {"type": "boolean"},
        "depose_totale": {"type": "boolean"},
        "hyper_centre": {"type": "boolean"},
    },
}
_LIGNES = {"type": "array", "items": {"type": "object", "properties": {
    "libelle": {"type": "string"}, "quantite": {"type": ["integer", "null"]}, "precisions": {"type": ["string", "null"]}},
    "required": ["libelle"]}}


def _outil(nom, description, proprietes, requis):
    return {"type": "function", "function": {"name": nom, "description": description, "parameters": {
        "type": "object", "properties": proprietes, "required": requis}}}


OUTILS = [
    _outil("catalogue", "Liste les produits de Bruno (libellé, référence, catégorie, éligibilité RGE).", {}, []),
    _outil("regle_tva", "Taux de TVA d'un produit selon les faits du chantier, avec la règle appliquée.",
           {"libelle": {"type": "string"}, "faits": _FAITS}, ["libelle", "faits"]),
    _outil("chiffrer", "Chiffre des lignes (fourniture + pose + majorations + TVA) selon les faits.",
           {"lignes": _LIGNES, "faits": _FAITS}, ["lignes", "faits"]),
    _outil("soumettre_pre_devis", "Termine : soumet le pré-devis brouillon à la validation de Bruno.",
           {"client_nom": {"type": ["string", "null"]}, "faits": _FAITS, "lignes": _LIGNES,
            "questions": {"type": "array", "items": {"type": "string"}}}, ["faits", "lignes", "questions"]),
]


def executer_outil(moteur: Moteur, nom: str, args: dict):
    if nom == "catalogue":
        return [dict(libelle=lib, ref=tb.get("ref_produit"),
                     categorie=(moteur.produits.get(tb.get("ref_produit") or "") or {}).get("categorie"),
                     eligible_rge=moteur.eligibilite(tb.get("ref_produit")).valeur)
                for lib, tb in moteur.tarifs_bruno.items()]
    if nom == "regle_tva":
        tb = moteur.tarifs_bruno.get(args.get("libelle"))
        if tb is None:
            return {"erreur": "libellé inconnu : appeler `catalogue`"}
        return moteur.tva_ligne(tb.get("ref_produit"), Contexte.depuis(args.get("faits"))).__dict__
    if nom == "chiffrer":
        lignes = [l for l in args.get("lignes", []) if l.get("libelle") in moteur.tarifs_bruno]
        c = moteur.chiffrer(lignes, Contexte.depuis(args.get("faits")))
        return {k: c[k] for k in ("total_ht", "total_ttc", "alertes")}
    return {"erreur": f"outil inconnu : {nom}"}


def preparer(texte: str, moteur: Moteur, clients: list[str]) -> tuple[dict, list[dict]]:
    """Renvoie (extraction au format de extract.notes, trace des appels d'outils)."""
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"Clients connus : {clients}\n\nNote de chantier :\n{texte}"}]
    trace = []
    for _ in range(MAX_TOURS):
        msg = llm.chat(messages, OUTILS, tache="agent_pre_devis")
        appels = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content"), "tool_calls": appels or None})
        if not appels:
            messages.append({"role": "user", "content": "Termine en appelant `soumettre_pre_devis`."})
            continue
        for a in appels:
            nom = a["function"]["name"]
            args = json.loads(a["function"].get("arguments") or "{}")
            if nom == "soumettre_pre_devis":
                trace.append(dict(outil=nom, arguments=args))
                questions = list(args.get("questions") or [])
                lignes = []
                for l in args.get("lignes") or []:
                    if l.get("libelle") in moteur.tarifs_bruno:
                        lignes.append(dict(libelle=l["libelle"], quantite=l.get("quantite"), precisions=l.get("precisions")))
                    else:
                        questions.append(f"produit hors tarifs : {l.get('libelle')}")
                faits = {k: (args.get("faits") or {}).get(k) for k in _FAITS["properties"]}
                for k in ("etage_sans_ascenseur", "depose_totale", "hyper_centre"):
                    faits[k] = bool(faits[k])
                return dict(client_nom=args.get("client_nom"), faits=faits, lignes=lignes, questions=questions), trace
            resultat = executer_outil(moteur, nom, args)
            trace.append(dict(outil=nom, arguments=args, resultat=resultat))
            messages.append({"role": "tool", "tool_call_id": a["id"], "content": json.dumps(resultat, ensure_ascii=False)})
    raise RuntimeError("l'agent n'a pas soumis de pré-devis dans le nombre de tours autorisé")
