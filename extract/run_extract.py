"""Étape 2 : extraction des documents (PDF, scans, notes) + contrôles par le moteur de règles.

Usage : python -m extract.run_extract      (après python -m etl.run_all)

Idempotent : les tables de l'étape 2 sont vidées puis rechargées ; les anomalies des
sources 'devis_pdf', 'factures', 'notes' et 'regles' sont remplacées.
"""
from __future__ import annotations

import json
from collections import Counter

from sqlalchemy import delete, select

from db.schema import (anomalie, client, devis, devis_ligne, devis_pdf, devis_pdf_ligne, ecriture,
                       facture_fournisseur, facture_ligne, fournisseur, fournisseur_alias, get_engine,
                       metadata, pre_devis, produit_bruno)
from domaine.regles import Contexte, charger_moteur
from etl.parsers import cle
from etl.run_all import DONNEES
from extract import devis_pdf as pdfx
from extract import factures as fx
from extract import llm
from extract import notes as nx

SOURCES = ("devis_pdf", "factures", "notes", "regles")


def anomalie_row(source, cle_, champ, type_, message, brute=None):
    return dict(source=source, ligne_source=None, cle=cle_, champ=champ,
                valeur_brute=brute, type=type_, message=message)


def main():
    engine = get_engine()
    metadata.create_all(engine)  # crée les tables de l'étape 2 si la base vient de l'étape 1
    anomalies: list[dict] = []

    with engine.begin() as cx:
        for t in (devis_pdf_ligne, devis_pdf, facture_ligne, facture_fournisseur):
            cx.execute(delete(t))
        cx.execute(delete(pre_devis).where(pre_devis.c.source != "saisie"))   # les saisies de Bruno sont conservées
        cx.execute(delete(anomalie).where(anomalie.c.source.in_(SOURCES)))

        moteur = charger_moteur(cx)
        bruno = {r["libelle"]: dict(r) for r in cx.execute(select(produit_bruno)).mappings()}
        clients = {r["nom"]: dict(r) for r in cx.execute(select(client)).mappings()}
        id_client = {cle(n): c["id"] for n, c in clients.items()}
        type_client = {n: c["type"] for n, c in clients.items()}
        suivi = {r["numero"]: dict(r) for r in cx.execute(select(devis)).mappings()}
        alias = {r["alias"]: r["fournisseur_id"] for r in cx.execute(select(fournisseur_alias)).mappings()}
        connus = {r["id"] for r in cx.execute(select(fournisseur.c.id)).mappings()}
        pieces = {r["piece"] for r in cx.execute(select(ecriture.c.piece)).mappings()}

        # ---------------------------------------------------------- 1. anciens devis PDF
        n_pdf = 0
        for f in sorted((DONNEES / "04-Devis-anciens").glob("*.pdf")):
            d = pdfx.parser_texte(pdfx.lire_texte(f))
            cid = id_client.get(cle(d["client_nom"]))
            cx.execute(devis_pdf.insert(), [dict({k: v for k, v in d.items() if k != "lignes"},
                                                 fichier=f.name, client_id=cid)])
            if d["lignes"]:
                cx.execute(devis_pdf_ligne.insert(),
                           [dict(l, fichier=f.name, libelle=l["libelle"] if l["libelle"] in bruno else None)
                            for l in d["lignes"]])
            tarifs = {k: v["prix_vente_ht"] for k, v in bruno.items()}
            for champ, typ, msg in pdfx.controler(d, f.name, tarifs):
                anomalies.append(anomalie_row("devis_pdf", d["numero"] or f.name, champ, typ, msg, f.name))
            s = suivi.get(d["numero"])
            if s is None:
                anomalies.append(anomalie_row("devis_pdf", d["numero"], "N°", "manquant",
                                              f"devis {d['numero']} ({f.name}) absent du suivi de Bruno"))
            else:
                if s["client_id"] != cid:
                    nom_suivi = next((n for n, c in clients.items() if c["id"] == s["client_id"]), "?")
                    anomalies.append(anomalie_row("devis_pdf", d["numero"], "client", "metier",
                                                  f"PDF au nom de {d['client_nom']}, suivi au nom de {nom_suivi}"))
                if s["montant_ht"] and d["total_ht"] and abs(s["montant_ht"] - d["total_ht"]) > 1:
                    anomalies.append(anomalie_row("devis_pdf", d["numero"], "montant", "metier",
                                                  f"PDF {d['total_ht']:.2f} € HT vs suivi {s['montant_ht']:.2f} €"))
                if s["tva_pct"] != d["tva_pct"]:
                    anomalies.append(anomalie_row("devis_pdf", d["numero"], "TVA", "metier",
                                                  f"PDF à {d['tva_pct']} % vs suivi à {s['tva_pct']} %"))
            n_pdf += 1

        # ---------------------------------------------------------- 2. factures scannées
        methodes = Counter()
        achats = {k: v["prix_achat_ht"] for k, v in bruno.items()}
        for f in sorted((DONNEES / "03-Factures-fournisseurs-scannees").glob("*.jpg")):
            data, methode, modele = fx.extraire(f)
            methodes[methode] += 1
            a, fid = fx.rapprocher_fournisseur(data["fournisseur_brut"], alias, connus)
            entete, lignes = fx.vers_lignes_sql(data, f.name, methode, modele, fid, list(bruno))
            cx.execute(facture_fournisseur.insert(), [entete])
            cx.execute(facture_ligne.insert(), lignes)
            for champ, typ, msg in fx.controler(data, f.name, a, fid, achats, pieces):
                anomalies.append(anomalie_row("factures", data["numero"], champ, typ, msg, f.name))
            for l in lignes:
                if l["libelle_bruno"] is None:
                    anomalies.append(anomalie_row("factures", data["numero"], "Désignation", "metier",
                                                  f"« {l['libelle']} » non rapproché des tarifs de Bruno"))

        # ---------------------------------------------------------- 3. notes de chantier -> pré-devis
        n_notes = Counter()
        for f in sorted((DONNEES / "05-Notes-de-chantier").glob("*.txt")):
            texte = f.read_text(encoding="utf-8")
            ext, methode = nx.extraire(texte, list(bruno), list(clients), type_client)
            n_notes[methode] += 1
            calcul = moteur.chiffrer(ext["lignes"], Contexte.depuis(ext["faits"]))
            cx.execute(pre_devis.insert(), [dict(
                source=f.name, client_nom=ext.get("client_nom"),
                client_id=id_client.get(cle(ext.get("client_nom") or "")), texte_note=texte,
                faits_json=json.dumps(dict(faits=ext["faits"], lignes=ext["lignes"]), ensure_ascii=False),
                calcul_json=json.dumps(calcul, ensure_ascii=False),
                questions_json=json.dumps(ext.get("questions", []), ensure_ascii=False),
                total_ht=calcul["total_ht"], methode=methode, statut="brouillon")])

        # ---------------------------------------------------------- 4. moteur de règles sur le suivi
        lignes_par_devis: dict[str, list[str]] = {}
        for r in cx.execute(select(devis_ligne)).mappings():
            lignes_par_devis.setdefault(r["numero_devis"], []).append(r["libelle"])
        tc_par_id = {c["id"]: c["type"] for c in clients.values()}
        for num, d in suivi.items():
            for dec in moteur.controler_devis(d, lignes_par_devis.get(num, []), tc_par_id.get(d["client_id"], "")):
                if dec.raison == "eligibilite":  # les autres cas sont déjà signalés par l'étape 1
                    anomalies.append(anomalie_row("regles", num, "TVA", "metier", dec.valeur, dec.regle))

        if anomalies:
            cx.execute(anomalie.insert(), anomalies)

    llm.vider_journal()                       # les appels au LLM sont écrits APRÈS la transaction (SQLite)
    print(f"Base : {engine.url}")
    print(f"  devis PDF          {n_pdf:>4}   (extraction déterministe)")
    print(f"  factures scannées  {sum(methodes.values()):>4}   {dict(methodes)}")
    print(f"  pré-devis (notes)  {sum(n_notes.values()):>4}   {dict(n_notes)}")
    print("Nouvelles anomalies :")
    for (s, t), n in sorted(Counter((a["source"], a["type"]) for a in anomalies).items()):
        print(f"  {s:<10} {t:<10} {n:>4}")


if __name__ == "__main__":
    main()
