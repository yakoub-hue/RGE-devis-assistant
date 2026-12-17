"""API du copilote Ateliers Michel (FastAPI).

    uvicorn api.main:app --reload            # http://localhost:8000/docs

Toutes les routes sont sous /api. Le front (dossier front/) est servi à la racine
en local ; en production il est déployé séparément sur Vercel et appelle cette API.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import text

from api import deps, graphrag
from domaine import analyses
from domaine.regles import Contexte
from etl.parsers import cle
from extract import llm
from extract import notes as nx

app = FastAPI(title="Copilote Ateliers Michel", version="3.0",
              description="Tableau de bord, alertes, référentiel, pré-devis et questions pour Bruno.")


def _origines():
    brut = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:8000,http://localhost:8080,https://*.vercel.app").split(",") if o.strip()]
    exactes = [o for o in brut if "*" not in o]
    motifs = "|".join(re.escape(o).replace(r"\*", "[a-z0-9-]+") for o in brut if "*" in o)
    return exactes, (motifs or None)


_exactes, _motif = _origines()
app.add_middleware(CORSMiddleware, allow_origins=_exactes, allow_origin_regex=_motif,
                   allow_methods=["*"], allow_headers=["*"])
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def reseau_prive(request, call_next):
    """Front public (Vercel, HTTPS) -> API sur localhost : Chrome exige l'accord « Private Network Access »."""
    reponse = await call_next(request)
    if request.headers.get("access-control-request-private-network") == "true":
        reponse.headers["Access-Control-Allow-Private-Network"] = "true"
    return reponse


def _rows(sql, **p):
    with deps.engine.connect() as cx:
        return [dict(r) for r in cx.execute(text(sql), p).mappings()]


# ------------------------------------------------------------------ santé
@app.get("/api/sante", tags=["système"])
def sante():
    with deps.engine.connect() as cx:
        n = cx.execute(text("SELECT COUNT(*) FROM devis")).scalar()
    cfg = llm.config()
    return dict(statut="ok", base=str(deps.engine.url.drivername), devis=n,
                neo4j=deps.neo4j() is not None,
                llm=dict(disponible=llm.disponible(), fournisseur=cfg["provider"], modele=cfg["model"]))


# ------------------------------------------------------------------ tableau de bord & analyses
@app.get("/api/dashboard", tags=["pilotage"])
def dashboard():
    with deps.engine.connect() as cx:
        return analyses.dashboard(cx)


@app.get("/api/ca", tags=["pilotage"])
def chiffre_affaires():
    with deps.engine.connect() as cx:
        return analyses.rapprochement_ca(cx)


@app.get("/api/fournisseurs/hors-accord", tags=["pilotage"])
def hors_accord():
    with deps.engine.connect() as cx:
        rows = analyses.achats_hors_accord(cx)
    return dict(total_remise_perdue=round(sum(r["remise_perdue"] for r in rows), 2), lignes=rows)


@app.get("/api/alertes", tags=["pilotage"])
def alertes(source: str | None = None, type: str | None = None, cle: str | None = None,  # noqa: A002
            q: str | None = None, limite: int = Query(200, le=1000)):
    with deps.engine.connect() as cx:
        return analyses.alertes(cx, source, type, cle, q, limite)


# ------------------------------------------------------------------ devis & clients
@app.get("/api/devis", tags=["activité"])
def liste_devis(statut: str | None = None, client: str | None = None):
    sql = ("SELECT d.numero, d.date_devis, c.nom AS client, d.ville, d.montant_ht, d.tva_pct, d.mention_rge, "
           "d.statut, d.nb_relances, d.doublon_suspect, "
           "(SELECT COUNT(*) FROM anomalie a WHERE a.cle = d.numero) AS nb_anomalies "
           "FROM devis d LEFT JOIN client c ON c.id = d.client_id WHERE 1=1")
    p = {}
    if statut:
        sql += " AND d.statut = :statut"; p["statut"] = statut              # noqa: E702
    if client:
        sql += " AND c.nom = :client"; p["client"] = client                # noqa: E702
    return _rows(sql + " ORDER BY d.numero", **p)


@app.get("/api/devis/{numero}", tags=["activité"])
def fiche_devis(numero: str):
    with deps.engine.connect() as cx:
        _, rep, data = graphrag.router(cx, numero)
    if not data:
        raise HTTPException(404, f"devis {numero} introuvable")
    data["pdf"] = _rows("SELECT * FROM devis_pdf WHERE numero = :n", n=numero)
    data["resume"] = rep
    return data


@app.get("/api/clients", tags=["activité"])
def clients():
    return _rows("SELECT c.*, COUNT(d.numero) AS nb_devis, "
                 "SUM(CASE WHEN d.statut = 'signe' THEN d.montant_ht ELSE 0 END) AS signe_ht "
                 "FROM client c LEFT JOIN devis d ON d.client_id = c.id GROUP BY c.id, c.nom, c.type ORDER BY c.nom")


@app.get("/api/factures", tags=["activité"])
def factures():
    fs = _rows("SELECT * FROM facture_fournisseur ORDER BY date_facture")
    lignes = _rows("SELECT * FROM facture_ligne")
    for f in fs:
        f["lignes"] = [l for l in lignes if l["numero_facture"] == f["numero"]]
    return fs


# ------------------------------------------------------------------ référentiel
@app.get("/api/referentiel/produits", tags=["référentiel"])
def produits():
    m = deps.moteur()
    out = []
    for p in m.produits.values():
        e = m.eligibilite(p["ref"])
        out.append(dict(p, eligible_rge=e.valeur, regle=e.regle, raison=e.raison))
    return out


@app.get("/api/referentiel/produits-bruno", tags=["référentiel"])
def produits_bruno():
    m = deps.moteur()
    return [dict(pb, eligible_rge=m.eligibilite(pb["ref_produit"]).valeur) for pb in m.tarifs_bruno.values()]


@app.get("/api/referentiel/regles", tags=["référentiel"])
def regles():
    return list(deps.moteur().regles.values())


# ------------------------------------------------------------------ pré-devis
class NotePreDevis(BaseModel):
    texte: str = Field(..., min_length=5, examples=["Mme Pasquier, appart 3e étage sans ascenseur, 4 fenêtres pvc 2v"])
    client_nom: str | None = None


class MajPreDevis(BaseModel):
    faits: dict | None = None
    lignes: list[dict] | None = None


def _pre_devis_out(r: dict) -> dict:
    r = dict(r)
    for k in ("faits_json", "calcul_json", "questions_json"):
        r[k.removesuffix("_json")] = json.loads(r.pop(k) or "null")
    return r


@app.get("/api/pre-devis", tags=["pré-devis"])
def liste_pre_devis():
    return [_pre_devis_out(r) for r in _rows("SELECT * FROM pre_devis ORDER BY id DESC")]


@app.get("/api/pre-devis/{pid}", tags=["pré-devis"])
def get_pre_devis(pid: int):
    rows = _rows("SELECT * FROM pre_devis WHERE id = :i", i=pid)
    if not rows:
        raise HTTPException(404, "pré-devis introuvable")
    return _pre_devis_out(rows[0])


@app.post("/api/pre-devis", tags=["pré-devis"], status_code=201)
def creer_pre_devis(note: NotePreDevis):
    """Note libre -> faits (LLM ou règles) -> chiffrage par le moteur de règles -> brouillon."""
    m = deps.moteur()
    clients = {r["nom"]: r for r in _rows("SELECT * FROM client")}
    ext, methode = nx.extraire(note.texte, list(m.tarifs_bruno), list(clients), {n: c["type"] for n, c in clients.items()})
    if note.client_nom:
        ext["client_nom"] = note.client_nom
    calcul = m.chiffrer(ext["lignes"], Contexte.depuis(ext["faits"]))
    cid = next((c["id"] for n, c in clients.items() if cle(n) == cle(ext.get("client_nom") or "")), None)
    with deps.engine.begin() as cx:
        pid = cx.execute(text(
            "INSERT INTO pre_devis (source, client_nom, client_id, texte_note, faits_json, calcul_json, questions_json, "
            "total_ht, methode, statut) VALUES ('saisie', :c, :cid, :t, :f, :k, :q, :tot, :m, 'brouillon') RETURNING id"),
            dict(c=ext.get("client_nom"), cid=cid, t=note.texte,
                 f=json.dumps(dict(faits=ext["faits"], lignes=ext["lignes"]), ensure_ascii=False),
                 k=json.dumps(calcul, ensure_ascii=False), q=json.dumps(ext.get("questions", []), ensure_ascii=False),
                 tot=calcul["total_ht"], m=methode)).scalar()
    deps.invalider_graphe()
    return get_pre_devis(pid)


@app.patch("/api/pre-devis/{pid}", tags=["pré-devis"])
def modifier_pre_devis(pid: int, maj: MajPreDevis):
    """Bruno corrige un fait (âge du logement, étage...) ou une ligne : le chiffrage est recalculé."""
    pd = get_pre_devis(pid)
    if pd["statut"] != "brouillon":
        raise HTTPException(409, "pré-devis déjà validé ou rejeté")
    faits = {**pd["faits"]["faits"], **(maj.faits or {})}
    lignes = maj.lignes if maj.lignes is not None else pd["faits"]["lignes"]
    calcul = deps.moteur().chiffrer(lignes, Contexte.depuis(faits))
    with deps.engine.begin() as cx:
        cx.execute(text("UPDATE pre_devis SET faits_json = :f, calcul_json = :k, total_ht = :t WHERE id = :i"),
                   dict(f=json.dumps(dict(faits=faits, lignes=lignes), ensure_ascii=False),
                        k=json.dumps(calcul, ensure_ascii=False), t=calcul["total_ht"], i=pid))
    return get_pre_devis(pid)


@app.post("/api/pre-devis/{pid}/{action}", tags=["pré-devis"])
def statuer_pre_devis(pid: int, action: str):
    statut = {"valider": "valide", "rejeter": "rejete"}.get(action)
    if statut is None:
        raise HTTPException(400, "action = valider | rejeter")
    pd = get_pre_devis(pid)
    if statut == "valide" and any(l["tva_pct"] is None for l in pd["calcul"]["lignes"]):
        raise HTTPException(409, "TVA non déterminée sur au moins une ligne : compléter les faits avant de valider")
    with deps.engine.begin() as cx:
        cx.execute(text("UPDATE pre_devis SET statut = :s WHERE id = :i"), dict(s=statut, i=pid))
    deps.invalider_graphe()
    return get_pre_devis(pid)


# ------------------------------------------------------------------ questions & graphe
class Question(BaseModel):
    question: str = Field(..., min_length=3, max_length=500)


@app.post("/api/question", tags=["questions"])
def question(q: Question):
    return graphrag.repondre(q.question)


@app.get("/api/question/exemples", tags=["questions"])
def exemples():
    return graphrag.EXEMPLES


@app.get("/api/graphe/voisinage", tags=["graphe"])
def voisinage(id: str, profondeur: int = Query(2, ge=1, le=3)):  # noqa: A002
    """Sous-graphe autour d'un nœud (n° de devis, nom de client, libellé, réf...). Neo4j inutile."""
    res = deps.graphe().voisinage(id, profondeur)
    if not res["noeuds"]:
        raise HTTPException(404, f"« {id} » introuvable dans le graphe")
    return res


@app.get("/api/graphe/stats", tags=["graphe"])
def graphe_stats():
    return deps.graphe().g.stats()


# ------------------------------------------------------------------ front servi en local
FRONT = Path(__file__).resolve().parents[1] / "front"
if FRONT.is_dir() and os.getenv("SERVIR_FRONT", "1") == "1":
    app.mount("/", StaticFiles(directory=FRONT, html=True), name="front")
