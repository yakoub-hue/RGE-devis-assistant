"""Anciens devis PDF -> lignes structurées.

Les PDF ont du texte natif : extraction déterministe (pdfplumber + regex), gratuite,
instantanée et reproductible. Un LLM n'apporterait rien ici (choix d'optimisation).
"""
from __future__ import annotations

import re
from pathlib import Path

import pdfplumber

from etl.parsers import cle, parse_nombre

_RE_NUM = re.compile(r"DEVIS\s*n°\s*(\S+)", re.I)
_RE_CLIENT = re.compile(r"Client\s*:\s*(.+)$", re.I | re.M)
_RE_LIGNE = re.compile(r"^\s*(\d+)\s*x\s+(.+?)\s+(\d{1,3}(?:[   ]\d{3})*[.,]\d{2})\s*€?\s*$", re.M)
_RE_POSE = re.compile(r"^\s*Pose[^\n]*?([\d\s]+(?:[.,]\d{2})?|-)\s*€?\s*$", re.M | re.I)
_RE_HT = re.compile(r"Total HT\s*([\d\s.,]+)", re.I)
_RE_TVA = re.compile(r"TVA\s*([\d.,]+)\s*%\s*([\d\s.,]+)", re.I)
_RE_TTC = re.compile(r"TTC\s*([\d\s.,]+)", re.I)
_RE_ATTEST = re.compile(r"Attestation TVA réduite\s*:\s*(.+)", re.I)


def numero_normalise(brut: str | None) -> str | None:
    """'D2026-099' -> 'D2026-099' ; 'D98' / 'DV90' -> 'D2026-098' / 'D2026-090'."""
    if not brut:
        return None
    m = re.fullmatch(r"D[A-Z]?(?:2026[-/])?0*(\d{1,4})", brut.strip().upper())
    return f"D2026-{int(m.group(1)):03d}" if m else None


def lire_texte(path: Path) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages)


def parser_texte(texte: str) -> dict:
    num = _RE_NUM.search(texte)
    cli = _RE_CLIENT.search(texte)
    lignes_texte = texte.splitlines()
    ville = None
    if cli:  # la ville est sur la ligne non vide qui suit « Client : »
        idx = next(i for i, l in enumerate(lignes_texte) if _RE_CLIENT.search(l))
        suite = [l.strip() for l in lignes_texte[idx + 1:] if l.strip()]
        ville = suite[0] if suite and not _RE_LIGNE.match(suite[0]) else None
    lignes = [dict(quantite=int(q), libelle=lib.strip(), montant_ht=parse_nombre(m))
              for q, lib, m in _RE_LIGNE.findall(texte)]
    pose = _RE_POSE.search(texte)
    tva = _RE_TVA.search(texte)
    att = _RE_ATTEST.search(texte)
    return dict(
        numero_brut=num.group(1) if num else None,
        numero=numero_normalise(num.group(1)) if num else None,
        client_nom=cli.group(1).strip() if cli else None, ville=ville, lignes=lignes,
        pose_ht=None if not pose or pose.group(1).strip() == "-" else parse_nombre(pose.group(1)),
        total_ht=parse_nombre(_RE_HT.search(texte).group(1)) if _RE_HT.search(texte) else None,
        tva_pct=parse_nombre(tva.group(1)) if tva else None,
        tva_montant=parse_nombre(tva.group(2)) if tva else None,
        total_ttc=parse_nombre(_RE_TTC.search(texte).group(1)) if _RE_TTC.search(texte) else None,
        attestation_fournie=None if not att else not cle(att.group(1)).startswith("non"),
    )


def controler(d: dict, fichier: str, tarifs: dict[str, float]) -> list[tuple[str, str, str]]:
    """Contrôles arithmétiques et de cohérence. Renvoie (champ, type, message)."""
    out = []
    somme = sum(l["montant_ht"] for l in d["lignes"]) + (d["pose_ht"] or 0)
    if d["total_ht"] is not None and abs(somme - d["total_ht"]) > 0.01:
        out.append(("Total HT", "metier", f"somme des lignes {somme:.2f} ≠ total HT {d['total_ht']:.2f}"))
    if d["pose_ht"] is None:
        out.append(("Pose", "manquant", "pose non chiffrée (« Pose incluse ? »)"))
    if None not in (d["total_ht"], d["tva_pct"], d["tva_montant"]):
        attendu = round(d["total_ht"] * d["tva_pct"] / 100, 2)
        if abs(attendu - d["tva_montant"]) > 0.01:
            out.append(("TVA", "metier", f"TVA {d['tva_montant']} ≠ {attendu} attendus"))
    if None not in (d["total_ht"], d["tva_montant"], d["total_ttc"]):
        attendu = round(d["total_ht"] + d["tva_montant"], 2)
        if abs(attendu - d["total_ttc"]) > 0.005:
            out.append(("TTC", "metier", f"TTC {d['total_ttc']} ≠ HT + TVA = {attendu} (erreur d'arrondi)"))
    if d["tva_pct"] == 5.5 and d["attestation_fournie"] is False:
        out.append(("Attestation", "metier", "TVA 5,5 % appliquée alors que l'attestation n'est pas fournie"))
    for l in d["lignes"]:
        pu = tarifs.get(l["libelle"])
        if pu is None:
            out.append(("Ligne", "metier", f"« {l['libelle']} » absent des tarifs de Bruno"))
        elif abs(l["quantite"] * pu - l["montant_ht"]) > 0.01:
            out.append(("Ligne", "metier", f"« {l['libelle']} » : {l['quantite']} × {pu} ≠ {l['montant_ht']}"))
    nom_fichier = cle(Path(fichier).stem.split("_")[1]) if "_" in fichier else ""
    if nom_fichier and d["client_nom"] and nom_fichier not in cle(d["client_nom"]):
        out.append(("Fichier", "format", f"nom de fichier trompeur : « {fichier} » concerne {d['client_nom']}"))
    if d["numero"] is None or d["numero_brut"] != d["numero"]:
        out.append(("N°", "format", f"numéro « {d['numero_brut']} » normalisé en {d['numero']}"))
    return out
