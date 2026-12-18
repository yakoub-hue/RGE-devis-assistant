"""Factures fournisseurs scannées -> données structurées (LLM vision), contrôlées par le code.

Pipeline :
  1. LLM vision (GPT-6.2 Sol par défaut) -> JSON imposé ;
  2. validation Python : somme des lignes = total HT, TVA recalculée, TTC ;
  3. rapprochement : désignation -> produit de Bruno, fournisseur -> référentiel ;
  4. si aucune clé LLM : repli sur la vérité terrain (data/verite_terrain/factures.json).

Le LLM lit ; le code vérifie. Une facture qui ne passe pas les contrôles est
signalée en anomalie, jamais corrigée en silence.
"""
from __future__ import annotations

import difflib
import json
import re
from datetime import date
from pathlib import Path

from etl.parsers import cle
from extract import llm

ROOT = Path(__file__).resolve().parents[1]
VERITE = json.loads((ROOT / "data" / "verite_terrain" / "factures.json").read_text(encoding="utf-8"))

SYSTEM = (
    "Tu extrais des factures fournisseurs scannées (menuiserie, France). Réponds UNIQUEMENT en JSON. "
    "Recopie les valeurs telles qu'imprimées, sans rien calculer ni corriger. Montants en nombres "
    "décimaux avec un point. Si une valeur est illisible, mets null."
)
USER = (
    "Extrais cette facture au format JSON exact :\n"
    '{"fournisseur_brut": str, "numero": str, "date": "AAAA-MM-JJ", '
    '"lignes": [[ref_fournisseur, designation, quantite, pu_ht], ...], '
    '"total_ht": float, "tva_pct": float, "total_ttc": float, '
    '"mention": str|null  (tampon ou annotation manuscrite : PAYÉ, voir avoir...)}'
)


def cle_fichier(path: Path) -> str:
    m = re.search(r"(\d{8})", path.name)
    return m.group(1) if m else path.stem


def extraire(path: Path) -> tuple[dict, str, str | None]:
    """Renvoie (données, méthode, modèle)."""
    if llm.disponible():
        try:
            data = llm.complete_json(SYSTEM, USER, image=path, tache="facture_scan")
            if not data.get("numero") or not data.get("lignes"):
                raise ValueError("réponse incomplète")
            data["lignes"] = [[l[0], l[1], int(l[2]), float(l[3])] for l in data["lignes"]]
            date.fromisoformat(data["date"])                       # date illisible -> repli
            for k in ("total_ht", "tva_pct", "total_ttc"):
                data[k] = float(data[k]) if data.get(k) is not None else None
            return data, "llm", llm.config()["model"]
        except Exception as e:  # noqa: BLE001 - un scan illisible ne doit pas bloquer tout le pipeline
            print(f"  [LLM] {path.name} : {e} -> repli sur la vérité terrain")
    k = cle_fichier(path)
    if k not in VERITE:
        raise KeyError(f"{path.name} : pas de clé LLM et pas de vérité terrain")
    return VERITE[k], "verite_terrain", None


def rapprocher_libelle(designation: str, libelles_bruno: list[str]) -> str | None:
    """Désignation imprimée -> libellé des tarifs perso (exact sur clé normalisée, sinon flou >= 0.85)."""
    par_cle = {cle(l): l for l in libelles_bruno}
    k = cle(designation)
    if k in par_cle:
        return par_cle[k]
    proche = difflib.get_close_matches(k, par_cle, n=1, cutoff=0.85)
    return par_cle[proche[0]] if proche else None


def rapprocher_fournisseur(brut: str, alias: dict[str, str | None], connus: set[str]) -> tuple[str | None, str | None]:
    """'KPRO Menuiseries' -> ('kpro', 'K-Line') ; "MENUIZ'OUEST" -> ('menuiz ouest', None)."""
    k = cle(brut)
    for a, fid in alias.items():
        if k == a or k.startswith(a + " ") or a.replace(" ", "") == k.replace(" ", ""):
            return a, fid
    for f in connus:
        if cle(f) in k:
            return None, f
    return None, None


def controler(f: dict, fichier: str, alias_trouve, fournisseur_id, tarifs_achat: dict[str, float],
              pieces_compta: set[str]) -> list[tuple[str, str, str]]:
    out = []
    somme = round(sum(q * pu for _, _, q, pu in f["lignes"]), 2)
    if f.get("total_ht") is not None and abs(somme - f["total_ht"]) > 0.01:
        out.append(("Total HT", "metier", f"somme des lignes {somme} ≠ total HT {f['total_ht']}"))
    if f.get("total_ht") is not None and f.get("tva_pct") is not None and f.get("total_ttc") is not None:
        ttc = round(f["total_ht"] * (1 + f["tva_pct"] / 100), 2)
        if abs(ttc - f["total_ttc"]) > 0.01:
            out.append(("TTC", "metier", f"TTC {f['total_ttc']} ≠ {ttc} attendus"))
    if fournisseur_id is None:
        out.append(("Fournisseur", "metier", f"« {f['fournisseur_brut']} » hors référentiel : aucun accord "
                                             "de remise applicable"))
    elif alias_trouve:
        out.append(("Fournisseur", "format", f"« {f['fournisseur_brut']} » rattaché à {fournisseur_id} "
                                            "(alias à valider)"))
    mention = (f.get("mention") or "").lower()
    if "avoir" in mention:
        out.append(("Mention", "metier", "« voir avoir » : avoir à rapprocher en comptabilité"))
    m = re.search(r"(\d{1,2})/(\d{1,2})", mention)
    d_fact = date.fromisoformat(f["date"]) if f.get("date") else None
    if m and d_fact:
        d_paie = date(d_fact.year, int(m.group(2)), int(m.group(1)))
        if d_paie < d_fact:
            out.append(("Mention", "metier", f"paiement noté le {d_paie:%d/%m} avant la date de facture "
                                             f"{d_fact:%d/%m/%Y}"))
    if f["numero"] not in pieces_compta:
        out.append(("N°", "manquant", f"facture {f['numero']} absente de l'export comptable"))
    for ref, des, q, pu in f["lignes"]:
        ref_achat = tarifs_achat.get(des)
        if ref_achat and abs(pu - ref_achat) / ref_achat > 0.05:
            out.append(("PU HT", "metier", f"« {des} » acheté {pu} € vs {ref_achat} € dans les tarifs "
                                           f"de Bruno ({(pu / ref_achat - 1) * 100:+.1f} %)"))
    return out


def vers_lignes_sql(f: dict, fichier: str, methode: str, modele, fournisseur_id, libelles_bruno):
    entete = dict(numero=f["numero"], fichier=fichier, fournisseur_brut=f["fournisseur_brut"],
                  fournisseur_id=fournisseur_id, date_facture=date.fromisoformat(f["date"]) if f.get("date") else None,
                  total_ht=f.get("total_ht"), tva_pct=f.get("tva_pct"), total_ttc=f.get("total_ttc"),
                  mention=f.get("mention"), methode=methode, modele=modele)
    lignes = [dict(numero_facture=f["numero"], ref_fournisseur=ref, libelle=des,
                   libelle_bruno=rapprocher_libelle(des, libelles_bruno), quantite=int(q), pu_ht=float(pu))
              for ref, des, q, pu in f["lignes"]]
    return entete, lignes
