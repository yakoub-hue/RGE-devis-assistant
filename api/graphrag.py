"""Questions de Bruno en langage naturel.

Stratégie en cascade (du moins cher au plus cher) :
  1. requêtes nommées : la question est reconnue (devis, client, produit, accords,
     risques, CA, poses) -> réponse exacte, instantanée, gratuite, sans LLM ;
  2. GraphRAG : sinon, si LLM + Neo4j sont disponibles, le LLM écrit une requête Cypher
     (lecture seule, vérifiée), on l'exécute, puis le LLM rédige la réponse à partir des
     résultats uniquement ;
  3. aide : sinon, exemples de questions reconnues.
"""
from __future__ import annotations

import json
import re

from sqlalchemy import text

from api import deps
from domaine import analyses
from etl.parsers import cle
from extract import llm
from graph.queries import SCHEMA

EXEMPLES = [
    "Où en est le devis D2026-018 ?",
    "Quels devis de Mme Pasquier posent problème ?",
    "La porte d'entrée alu est-elle éligible à la TVA à 5,5 % ?",
    "Combien je perds en achetant hors accord fournisseur ?",
    "Quels devis sont à risque sur la TVA ?",
    "Chiffre d'affaires signé, facturé, encaissé ?",
    "Quelles poses ont dépassé les heures prévues ?",
]
_INTERDIT = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|CALL|LOAD|FOREACH)\b", re.I)


def _eur(x) -> str:
    return f"{x:,.2f} €".replace(",", " ").replace(".", ",") if x is not None else "?"


# ------------------------------------------------------------------ 1. intentions reconnues
def _devis(cx, num: str):
    d = cx.execute(text("SELECT d.*, c.nom AS client FROM devis d LEFT JOIN client c ON c.id = d.client_id "
                        "WHERE numero = :n"), dict(n=num)).mappings().first()
    if not d:
        return f"Le devis {num} n'existe pas dans le suivi.", {}
    d = dict(d)
    lignes = [dict(r) for r in cx.execute(text("SELECT libelle, quantite FROM devis_ligne WHERE numero_devis = :n"),
                                          dict(n=num)).mappings()]
    tc = cx.execute(text("SELECT type FROM client WHERE id = :i"), dict(i=d["client_id"])).scalar() or ""
    regles = [x.valeur for x in deps.moteur().controler_devis(d, [l["libelle"] for l in lignes], tc)]
    anos = analyses.alertes(cx, cle=num)
    rep = (f"**{num}** — {d['client']} ({d['ville']}), {_eur(d['montant_ht'])} HT, TVA {d['tva_pct']} %, "
           f"statut **{d['statut']}**, {d['nb_relances']} relance(s).\n"
           + "".join(f"- {l['quantite'] or '?'} × {l['libelle']}\n" for l in lignes)
           + (f"\n⚠️ Règles : " + " ; ".join(regles) if regles else "\n✅ Aucune règle TVA enfreinte.")
           + (f"\n{len(anos)} anomalie(s) liée(s), dont : {anos[0]['message']}" if anos else ""))
    return rep, dict(devis=d, lignes=lignes, regles=regles, anomalies=anos)


def _client(cx, nom: str):
    rows = [dict(r) for r in cx.execute(text(
        "SELECT d.numero, d.statut, d.montant_ht, d.tva_pct, d.mention_rge, c.type FROM devis d "
        "JOIN client c ON c.id = d.client_id WHERE c.nom = :n ORDER BY d.numero"), dict(n=nom)).mappings()]
    m = deps.moteur()
    lignes = {}
    for r in cx.execute(text("SELECT numero_devis, libelle FROM devis_ligne")).mappings():
        lignes.setdefault(r["numero_devis"], []).append(r["libelle"])
    problemes = []
    for r in rows:
        regles = [x.valeur for x in m.controler_devis(r, lignes.get(r["numero"], []), r["type"])]
        r["problemes"] = regles + [a["message"] for a in analyses.alertes(cx, cle=r["numero"]) if a["type"] == "metier"]
        if r["problemes"]:
            problemes.append(r)
    signe = sum(r["montant_ht"] or 0 for r in rows if r["statut"] == "signe")
    rep = (f"**{nom}** : {len(rows)} devis, {_eur(signe)} HT signés. "
           f"{len(problemes)} devis avec un problème :\n"
           + "".join(f"- {r['numero']} ({r['statut']}, {_eur(r['montant_ht'])}) : {r['problemes'][0]}\n"
                     for r in problemes[:10]))
    return rep, dict(client=nom, devis=rows)


def _produit(cx, libelle: str):
    m = deps.moteur()
    tb = m.tarifs_bruno.get(libelle, {})
    ref = tb.get("ref_produit")
    e = m.eligibilite(ref)
    p = m.produits.get(ref or "", {})
    rep = (f"**{libelle}** → référentiel : {ref or 'aucune correspondance'}"
           f"{' (correspondance à valider)' if tb.get('a_valider') else ''}.\n"
           f"Éligibilité RGE / TVA 5,5 % : **{'oui' if e.valeur else 'non'}** — {e.raison}"
           f"{f' (règle {e.regle})' if e.regle else ''}.\n"
           "Rappel : le taux réduit exige aussi un logement de plus de 2 ans, l'attestation du client et la mention "
           "RGE sur le devis.")
    if p:
        rep += f"\nFournisseur officiel : {p['fournisseur_id']}, pose {p['temps_pose_h']} h."
    return rep, dict(produit_bruno=tb, produit=p, eligibilite=e.__dict__)


def _accords(cx):
    rows = analyses.achats_hors_accord(cx)
    total = sum(r["remise_perdue"] for r in rows)
    rep = (f"Remises perdues sur les factures scannées : **{_eur(total)}** "
           f"({len(rows)} lignes achetées hors du fournisseur qui a l'accord).\n"
           + "".join(f"- {r['facture']} : {r['quantite']} × {r['produit']} chez {r['vendeur']} au lieu de "
                     f"{r['fournisseur_accord']} (-{r['remise_pct']:g} %) → {_eur(r['remise_perdue'])}\n" for r in rows[:6]))
    return rep, dict(lignes=rows, total=total)


def _risques(cx):
    m = deps.moteur()
    lignes = {}
    for r in cx.execute(text("SELECT numero_devis, libelle FROM devis_ligne")).mappings():
        lignes.setdefault(r["numero_devis"], []).append(r["libelle"])
    out = []
    for d in cx.execute(text("SELECT d.*, c.nom AS client, c.type AS tc FROM devis d "
                             "JOIN client c ON c.id = d.client_id")).mappings():
        regles = [x.valeur for x in m.controler_devis(dict(d), lignes.get(d["numero"], []), d["tc"])]
        if regles and d["tva_pct"] is not None:
            out.append(dict(numero=d["numero"], client=d["client"], statut=d["statut"],
                            montant_ht=d["montant_ht"], problemes=regles))
    out.sort(key=lambda r: (r["statut"] != "signe", -len(r["problemes"])))
    rep = (f"**{len(out)} devis** présentent un risque TVA (signés en premier) :\n"
           + "".join(f"- {r['numero']} {r['client']} ({r['statut']}) : {r['problemes'][0]}\n" for r in out[:10]))
    return rep, dict(devis=out)


def _ca(cx):
    r = analyses.rapprochement_ca(cx)
    g = r["global"]
    rep = (f"Signé (suivi, HT) : **{_eur(g['signe_ht'])}** · facturé (compta, journal VE) : **{_eur(g['facture'])}** · "
           f"virements clients encaissés : **{_eur(g['encaisse_virements'])}** · "
           f"{g['virements_non_identifies']} virements non identifiés.\n_{g['note']}_")
    return rep, r


def _poses(cx):
    rows = [dict(r) for r in cx.execute(text(
        "SELECT p.date_pose, p.equipe, p.ouvrage, p.heures_prevues, p.heures_reelles, c.nom AS client FROM pose p "
        "LEFT JOIN client c ON c.id = p.client_id WHERE p.heures_reelles > p.heures_prevues * 1.25 "
        "ORDER BY p.heures_reelles - p.heures_prevues DESC")).mappings()]
    rep = (f"**{len(rows)} poses** ont dépassé de plus de 25 % les heures prévues :\n"
           + "".join(f"- {r['date_pose']} {r['client']} — {r['ouvrage']} : {r['heures_prevues']:g} h prévues, "
                     f"{r['heures_reelles']:g} h réelles ({r['equipe']})\n" for r in rows[:8]))
    return rep, dict(poses=rows)


def router(cx, question: str):
    q, k = question.lower(), cle(question)
    m = re.search(r"\bD\s?(?:2026[-/])?0*(\d{1,3})\b", question, re.I)
    if m:
        return "devis", *_devis(cx, f"D2026-{int(m.group(1)):03d}")
    for nom in [r[0] for r in cx.execute(text("SELECT nom FROM client"))]:
        if any(len(w) > 3 and w in k.split() for w in cle(nom).split() if w not in ("mme", "residence")):
            return "client", *_client(cx, nom)
    for lib in deps.moteur().tarifs_bruno:
        mots = [w for w in cle(lib).split() if len(w) > 2 and w not in ("vantaux", "vantail")]
        if mots and all(w in k for w in mots):
            return "produit", *_produit(cx, lib)
    if re.search(r"accord|remise|hors.?accord", q):
        return "accords", *_accords(cx)
    if re.search(r"chiffre|\bca\b|encaiss|factur", q):
        return "ca", *_ca(cx)
    if re.search(r"pose|heure|d[ée]pass", q):
        return "poses", *_poses(cx)
    if re.search(r"risque|enfrei|tva|probl", q):
        return "risques", *_risques(cx)
    return None, None, None


# ------------------------------------------------------------------ 2. GraphRAG (LLM + Neo4j)
def text_to_cypher(question: str) -> str:
    r = llm.complete_json(
        "Tu traduis des questions en Cypher Neo4j, en LECTURE SEULE. Réponds en JSON {\"cypher\": str}. "
        "Utilise uniquement ce schéma, renvoie des propriétés (pas des nœuds entiers) et termine par LIMIT 50.",
        f"Schéma :\n{SCHEMA}\nQuestion : {question}")
    cypher = r["cypher"].strip().rstrip(";")
    if _INTERDIT.search(cypher):
        raise ValueError("requête refusée : écriture interdite")
    if not re.search(r"\bLIMIT\s+\d+\s*$", cypher, re.I):
        cypher += " LIMIT 50"
    return cypher


def graphrag(question: str) -> dict:
    cypher = text_to_cypher(question)
    rows = deps.cypher_lecture(cypher)
    r = llm.complete_json(
        "Tu es l'assistant de Bruno, menuisier. Réponds en français, brièvement, UNIQUEMENT à partir des "
        "résultats fournis. Si les résultats sont vides ou insuffisants, dis-le. JSON {\"reponse\": str}.",
        f"Question : {question}\nRequête : {cypher}\nRésultats : {json.dumps(rows[:50], ensure_ascii=False, default=str)}")
    return dict(reponse=r["reponse"], methode="graphrag", cypher=cypher, donnees=rows)


# ------------------------------------------------------------------ point d'entrée
def repondre(question: str) -> dict:
    with deps.engine.connect() as cx:
        intention, rep, donnees = router(cx, question)
    if intention:
        return dict(reponse=rep, methode="requete_nommee", intention=intention, donnees=donnees)
    if llm.disponible() and deps.neo4j() is not None:
        try:
            return graphrag(question)
        except Exception as e:  # noqa: BLE001
            return dict(reponse=f"Je n'ai pas pu répondre via le graphe ({e}).", methode="erreur", exemples=EXEMPLES)
    return dict(reponse="Je ne reconnais pas cette question. Exemples de questions que je sais traiter :",
                methode="aide", exemples=EXEMPLES)
