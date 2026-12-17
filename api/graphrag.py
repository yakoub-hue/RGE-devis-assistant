"""Questions de Bruno en langage naturel, avec réponses SOURCÉES.

Stratégie en cascade (du moins cher au plus cher) :
  1. requêtes nommées : la question est reconnue (TVA d'un produit, devis, client, accords,
     remises, risques, CA, poses, brief) -> réponse exacte, instantanée, gratuite, sans LLM ;
  2. GraphRAG : sinon, si LLM + Neo4j sont disponibles, le LLM écrit une requête Cypher
     (lecture seule, vérifiée), on l'exécute, puis le LLM rédige la réponse à partir des
     résultats uniquement ;
  3. aide : sinon, exemples de questions reconnues.

Chaque réponse renvoie `sources` : les fichiers, onglets, lignes et relations du graphe qui la
justifient (règle du kit : « une affirmation sans preuve ne compte pas »).
"""
from __future__ import annotations

import json
import re

from sqlalchemy import text

from api import deps
from domaine import analyses
from domaine.analyses import PLANNING, REFERENTIEL, SUIVI
from domaine.regles import Contexte
from etl.parsers import cle
from extract import llm
from extract.notes import MOTIFS
from graph.queries import SCHEMA

COMPTA = "export_compta_2026_cabinet.csv"
EXEMPLES = [
    "Quelle TVA pour la baie alu des Gaudin ?",
    "Quel fournisseur a un accord actif ?",
    "Où en est le devis D2026-018 ?",
    "Quels devis de Mme Pasquier posent problème ?",
    "La porte d'entrée alu est-elle éligible à la TVA à 5,5 % ?",
    "Combien je perds en achetant hors accord fournisseur ?",
    "Quels devis sont à risque sur la TVA ?",
    "Chiffre d'affaires signé, facturé, encaissé ?",
    "Quelles poses ont dépassé les heures prévues ?",
    "Qu'est-ce que j'ai à faire aujourd'hui ?",
]
_INTERDIT = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|CALL|LOAD|FOREACH)\b", re.I)


def _eur(x) -> str:
    return f"{x:,.2f} €".replace(",", " ").replace(".", ",") if x is not None else "?"


def _source_regle(code: str | None) -> str | None:
    if not code:
        return None
    r = deps.moteur().regles.get(code, {})
    return f"règle {code} — {REFERENTIEL}, onglet Regles_RGE_2026" + (f" ({r['source']})" if r.get("source") else "")


_MOTS_VIDES = {"pour", "avec", "dans", "est", "elle", "quel", "quelle", "taux", "eligible", "sans", "chez",
               "mairie", "maison", "porte", "fenetre", "fenetres", "volet", "volets", "baie", "alu", "bois", "pvc"}


def _produit_dans(question: str) -> tuple[str, str | None] | None:
    """Repère un produit dans la question -> (nom affiché, référence du référentiel).

    1. un mot propre à un produit du référentiel (« solaire », « dressing », « galandage »...) -> ce produit ;
    2. sinon le vocabulaire de Bruno (mêmes motifs que la lecture des notes de chantier)."""
    m = deps.moteur()
    mots = {w for w in cle(question).split() if len(w) >= 5 and w not in _MOTS_VIDES}
    vocab_bruno = {w for lib in m.tarifs_bruno for w in cle(lib).split()}
    for ref, p in m.produits.items():
        distinctifs = {w for w in cle(p["designation"]).split() if len(w) >= 5} - vocab_bruno - _MOTS_VIDES
        if mots & distinctifs:
            return p["designation"], ref
    for motif, lib in MOTIFS:
        if re.search(motif, question, re.I) and lib in m.tarifs_bruno:
            return lib, m.tarifs_bruno[lib].get("ref_produit")
    return None


def _client_dans(cx, question: str) -> str | None:
    k = cle(question).split()
    for nom in [r[0] for r in cx.execute(text("SELECT nom FROM client"))]:
        if any(len(w) > 3 and w in k for w in cle(nom).split() if w not in ("mme", "residence")):
            return nom
    return None


# ------------------------------------------------------------------ 1. intentions reconnues
def _tva(cx, produit: tuple[str, str | None], client: str | None):
    """« Quelle TVA pour la baie alu des Gaudin ? » : produit + faits du chantier -> moteur de règles."""
    m = deps.moteur()
    libelle, ref = produit
    faits, preuve_faits = {}, None
    if client:
        pd = cx.execute(text("SELECT source, faits_json, texte_note FROM pre_devis WHERE client_nom = :c "
                             "ORDER BY id DESC"), dict(c=client)).mappings().first()
        tc = cx.execute(text("SELECT type FROM client WHERE nom = :c"), dict(c=client)).scalar()
        if pd:
            faits = json.loads(pd["faits_json"])["faits"]
            an = re.search(r"(?:maison|immeuble|construit\w*)\s+(?:de\s+|en\s+)?(1[89]\d\d|20\d\d)", pd["texte_note"], re.I)
            preuve_faits = (f"note de chantier {pd['source']}" + (f" : logement de {an.group(1)}" if an else ""))
        elif tc == "particulier":
            faits = {"type_local": "habitation"}
        elif tc:
            faits = {"type_local": tc}
    dec = m.tva_ligne(ref, Contexte.depuis(faits))
    elig = m.eligibilite(ref)
    sources = [s for s in (_source_regle(dec.regle or elig.regle),
                           f"produit {ref} — {REFERENTIEL}, onglet Grille_Tarifs_Fournisseurs" if ref else None,
                           f"graphe : (Produit {ref})-[:{'ELIGIBLE' if elig.valeur else 'NON_ELIGIBLE'}]->(Regle {elig.regle})"
                           if elig.regle else None, preuve_faits) if s]
    qui = f" chez {client}" if client else ""
    if dec.valeur is None:
        rep = (f"**TVA à déterminer** pour « {libelle} »{qui} : {dec.raison}.\n"
               f"Côté produit : {elig.raison} ({'éligible' if elig.valeur else 'non éligible'} au taux réduit).")
    else:
        taux = f"{dec.valeur:g}".replace(".", ",")
        rep = f"**{taux} %** pour « {libelle} »{qui} (règle {dec.regle}) : {dec.raison}."
        if preuve_faits:
            rep += f"\nFaits du chantier : {preuve_faits}."
    if dec.valeur == 5.5:
        rep += "\nÀ ne pas oublier : attestation du client et mention RGE sur le devis."
    return rep, dict(produit=libelle, ref=ref, client=client, faits=faits, decision=dec.__dict__), sources


def _devis(cx, num: str):
    d = cx.execute(text("SELECT d.*, c.nom AS client FROM devis d LEFT JOIN client c ON c.id = d.client_id "
                        "WHERE numero = :n"), dict(n=num)).mappings().first()
    if not d:
        return f"Le devis {num} n'existe pas dans le suivi.", {}, [SUIVI]
    d = dict(d)
    lignes = [dict(r) for r in cx.execute(text("SELECT libelle, quantite FROM devis_ligne WHERE numero_devis = :n"),
                                          dict(n=num)).mappings()]
    tc = cx.execute(text("SELECT type FROM client WHERE id = :i"), dict(i=d["client_id"])).scalar() or ""
    decs = deps.moteur().controler_devis(d, [l["libelle"] for l in lignes], tc)
    regles = [x.valeur for x in decs]
    anos = analyses.alertes(cx, cle=num)
    rep = (f"**{num}** — {d['client']} ({d['ville']}), {_eur(d['montant_ht'])} HT, TVA {d['tva_pct']} %, "
           f"statut **{d['statut']}**, {d['nb_relances']} relance(s).\n"
           + "".join(f"- {l['quantite'] or '?'} × {l['libelle']}\n" for l in lignes)
           + ("\n⚠️ Règles : " + " ; ".join(regles) if regles else "\n✅ Aucune règle TVA enfreinte.")
           + (f"\n{len(anos)} anomalie(s) liée(s), dont : {anos[0]['message']}" if anos else ""))
    sources = [f"{SUIVI}, ligne {d['ligne_source']}"] + [s for s in {_source_regle(x.regle) for x in decs} if s]
    sources += sorted({f"{a['valeur_brute']}" for a in anos if a["source"] == "devis_pdf" and a["valeur_brute"]})
    return rep, dict(devis=d, lignes=lignes, regles=regles, anomalies=anos), sources


def _client(cx, nom: str):
    rows = [dict(r) for r in cx.execute(text(
        "SELECT d.numero, d.statut, d.montant_ht, d.tva_pct, d.mention_rge, d.ligne_source, c.type FROM devis d "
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
    lignes_src = ", ".join(str(r["ligne_source"]) for r in problemes[:10])
    return rep, dict(client=nom, devis=rows), [f"{SUIVI}, lignes {lignes_src}" if lignes_src else SUIVI,
                                               "moteur de règles (domaine/regles.py) appliqué au référentiel"]


def _produit(cx, produit: tuple[str, str | None]):
    m = deps.moteur()
    libelle, ref = produit
    tb = m.tarifs_bruno.get(libelle, {})
    e = m.eligibilite(ref)
    p = m.produits.get(ref or "", {})
    rep = (f"**{libelle}** → référentiel : {ref or 'aucune correspondance'}"
           f"{' (correspondance à valider)' if tb.get('a_valider') else ''}.\n"
           f"Éligibilité RGE / TVA 5,5 % : **{'oui' if e.valeur else 'non'}** — {e.raison}"
           f"{f' (règle {e.regle})' if e.regle else ''}.\n"
           "Le taux réduit exige aussi un logement de plus de 2 ans, l'attestation du client et la mention "
           "RGE sur le devis.")
    if p:
        rep += f"\nFournisseur officiel : {p['fournisseur_id']}, pose {p['temps_pose_h']} h."
    sources = [s for s in (_source_regle(e.regle),
                           f"produit {ref} — {REFERENTIEL}, onglet Grille_Tarifs_Fournisseurs ({p.get('source')})" if p else None,
                           "tarifs perso de Bruno (correspondance etl/correspondances.json)" if tb else None) if s]
    return rep, dict(produit_bruno=tb, produit=p, eligibilite=e.__dict__), sources


def _accords_actifs(cx):
    rows = [dict(r) for r in cx.execute(text(
        "SELECT id, accord_actif, remise_pct, date_fin_accord FROM fournisseur WHERE date_fin_accord IS NOT NULL "
        "ORDER BY accord_actif DESC, remise_pct DESC")).mappings()]
    ref = analyses.date_reference()
    lignes = []
    for r in rows:
        fin = analyses._d(r["date_fin_accord"])
        if r["accord_actif"] and fin >= ref:
            lignes.append(f"- **{r['id']}** : -{r['remise_pct']:g} %, jusqu'au {fin:%d/%m/%Y} ({(fin - ref).days} jours)")
        else:
            lignes.append(f"- {r['id']} : accord **expiré** le {fin:%d/%m/%Y}")
    actifs = sum(1 for r in rows if r["accord_actif"])
    rep = f"{actifs} fournisseurs ont un accord actif :\n" + "\n".join(lignes)
    return rep, dict(accords=rows), [f"{REFERENTIEL}, onglet Accords_Fournisseurs",
                                     "graphe : (Fournisseur)-[:A_NEGOCIE]->(Accord)"]


def _remises(cx):
    rows = analyses.achats_hors_accord(cx)
    total = sum(r["remise_perdue"] for r in rows)
    rep = (f"Remises perdues sur les factures scannées : **{_eur(total)}** "
           f"({len(rows)} lignes achetées hors du fournisseur qui a l'accord).\n"
           + "".join(f"- {r['facture']} : {r['quantite']} × {r['produit']} chez {r['vendeur']} au lieu de "
                     f"{r['fournisseur_accord']} (-{r['remise_pct']:g} %) → {_eur(r['remise_perdue'])}\n" for r in rows[:6]))
    factures = sorted({r["facture"] for r in rows})
    return rep, dict(lignes=rows, total=total), [f"factures scannées {', '.join(factures)}",
                                                 f"{REFERENTIEL}, onglets Grille_Tarifs_Fournisseurs et Accords_Fournisseurs"]


def _risques(cx):
    m = deps.moteur()
    lignes = {}
    for r in cx.execute(text("SELECT numero_devis, libelle FROM devis_ligne")).mappings():
        lignes.setdefault(r["numero_devis"], []).append(r["libelle"])
    out, codes = [], set()
    for d in cx.execute(text("SELECT d.*, c.nom AS client, c.type AS tc FROM devis d "
                             "JOIN client c ON c.id = d.client_id")).mappings():
        decs = m.controler_devis(dict(d), lignes.get(d["numero"], []), d["tc"])
        if decs and d["tva_pct"] is not None:
            codes |= {x.regle for x in decs}
            out.append(dict(numero=d["numero"], client=d["client"], statut=d["statut"],
                            montant_ht=d["montant_ht"], problemes=[x.valeur for x in decs]))
    out.sort(key=lambda r: (r["statut"] != "signe", -len(r["problemes"])))
    rep = (f"**{len(out)} devis** présentent un risque TVA (signés en premier) :\n"
           + "".join(f"- {r['numero']} {r['client']} ({r['statut']}) : {r['problemes'][0]}\n" for r in out[:10]))
    return rep, dict(devis=out), [SUIVI] + sorted(s for s in map(_source_regle, codes) if s)


def _ca(cx):
    r = analyses.rapprochement_ca(cx)
    g = r["global"]
    p = analyses.ca_previsionnel(cx)
    rep = (f"Signé (suivi, HT) : **{_eur(g['signe_ht'])}** · prévisionnel : **{_eur(p['previsionnel_ht'])}** "
           f"({p['methode']}) · facturé (compta, journal VE) : **{_eur(g['facture'])}** · "
           f"virements clients encaissés : **{_eur(g['encaisse_virements'])}** · "
           f"{g['virements_non_identifies']} virements non identifiés.\n_{g['note']}_")
    return rep, r, [SUIVI, f"{COMPTA} (journaux VE et BQ)"]


def _poses(cx):
    rows = [dict(r) for r in cx.execute(text(
        "SELECT p.date_pose, p.equipe, p.ouvrage, p.heures_prevues, p.heures_reelles, p.ligne_source, c.nom AS client "
        "FROM pose p LEFT JOIN client c ON c.id = p.client_id WHERE p.heures_reelles > p.heures_prevues * 1.25 "
        "ORDER BY p.heures_reelles - p.heures_prevues DESC")).mappings()]
    rep = (f"**{len(rows)} poses** ont dépassé de plus de 25 % les heures prévues :\n"
           + "".join(f"- {r['date_pose']} {r['client']} — {r['ouvrage']} : {r['heures_prevues']:g} h prévues, "
                     f"{r['heures_reelles']:g} h réelles ({r['equipe']})\n" for r in rows[:8]))
    return rep, dict(poses=rows), [f"{PLANNING}, lignes {', '.join(str(r['ligne_source']) for r in rows[:8])}"]


def _brief(cx):
    b = analyses.brief(cx)
    return b["texte"], b, b["sources"]


def router(cx, question: str):
    """Renvoie (intention, réponse, données, sources) ou (None, None, None, None)."""
    q = question.lower()
    m = re.search(r"\bD\s?(?:2026[-/])?0*(\d{1,3})\b", question, re.I)
    if m:
        return "devis", *_devis(cx, f"D2026-{int(m.group(1)):03d}")
    produit = _produit_dans(question)
    client = _client_dans(cx, question)
    if produit and re.search(r"\btva\b|taux", q) and not re.search(r"[ée]ligib", q):
        return "tva", *_tva(cx, produit, client)
    if re.search(r"aujourd|brief|ma journ[ée]e|quoi faire|à faire", q):
        return "brief", *_brief(cx)
    if client:
        return "client", *_client(cx, client)
    if produit:
        return "produit", *_produit(cx, produit)
    if re.search(r"accord", q) and re.search(r"actif|expir|fin|quel|lesquels|liste", q) \
            and not re.search(r"perd|remise|hors", q):
        return "accords", *_accords_actifs(cx)
    if re.search(r"accord|remise|hors.?accord", q):
        return "remises", *_remises(cx)
    if re.search(r"chiffre|\bca\b|encaiss|factur|pr[ée]vision", q):
        return "ca", *_ca(cx)
    if re.search(r"pose|heure|d[ée]pass", q):
        return "poses", *_poses(cx)
    if re.search(r"risque|enfrei|tva|probl", q):
        return "risques", *_risques(cx)
    return None, None, None, None


# ------------------------------------------------------------------ 2. GraphRAG (LLM + Neo4j)
def text_to_cypher(question: str) -> str:
    r = llm.complete_json(
        "Tu traduis des questions en Cypher Neo4j, en LECTURE SEULE. Réponds en JSON {\"cypher\": str}. "
        "Utilise uniquement ce schéma, renvoie des propriétés (pas des nœuds entiers), inclus la propriété "
        "`source` des nœuds quand elle existe, et termine par LIMIT 50.",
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
        "résultats fournis, et termine par la source (propriété `source` ou relation du graphe utilisée). "
        "Si les résultats sont vides ou insuffisants, dis-le. JSON {\"reponse\": str}.",
        f"Question : {question}\nRequête : {cypher}\nRésultats : {json.dumps(rows[:50], ensure_ascii=False, default=str)}")
    sources = sorted({str(v) for row in rows for k, v in row.items() if "source" in k and v})
    return dict(reponse=r["reponse"], methode="graphrag", cypher=cypher, donnees=rows,
                sources=sources or [f"graphe Neo4j : {cypher}"])


# ------------------------------------------------------------------ point d'entrée
def repondre(question: str) -> dict:
    with deps.engine.connect() as cx:
        intention, rep, donnees, sources = router(cx, question)
    if intention:
        return dict(reponse=rep, methode="requete_nommee", intention=intention, donnees=donnees, sources=sources)
    if llm.disponible() and deps.neo4j() is not None:
        try:
            return graphrag(question)
        except Exception as e:  # noqa: BLE001
            return dict(reponse=f"Je n'ai pas pu répondre via le graphe ({e}).", methode="erreur",
                        exemples=EXEMPLES, sources=[])
    return dict(reponse="Je ne reconnais pas cette question. Exemples de questions que je sais traiter :",
                methode="aide", exemples=EXEMPLES, sources=[])
