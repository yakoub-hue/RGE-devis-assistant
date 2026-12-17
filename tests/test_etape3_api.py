"""Étape 3 : API FastAPI (sans LLM ni Neo4j : tout doit fonctionner en mode déterministe)."""
import pytest


@pytest.fixture(scope="module")
def client(base):
    from fastapi.testclient import TestClient

    from api.main import app
    return TestClient(app)


def test_sante(client):
    r = client.get("/api/sante").json()
    assert r["statut"] == "ok" and r["devis"] == 95 and r["neo4j"] is False and r["llm"]["disponible"] is False


def test_dashboard(client):
    d = client.get("/api/dashboard").json()
    assert d["devis"]["total"] == 95
    assert d["poses"]["depassements_25pct"] == 23
    assert d["achats_hors_accord"] > 0
    assert sum(a["nb"] for a in d["anomalies"]) > 265          # étape 1 + étape 2


def test_alertes_priorisees_et_filtres(client):
    rows = client.get("/api/alertes").json()
    assert [r["priorite"] for r in rows] == sorted(r["priorite"] for r in rows)
    f = client.get("/api/alertes", params={"source": "factures", "q": "comptable"}).json()
    assert len(f) == 6 and all(r["source"] == "factures" for r in f)


def test_devis(client):
    assert len(client.get("/api/devis").json()) == 95
    assert all(d["statut"] == "signe" for d in client.get("/api/devis", params={"statut": "signe"}).json())
    fiche = client.get("/api/devis/D2026-018").json()
    assert fiche["devis"]["numero"] == "D2026-018" and fiche["pdf"][0]["fichier"] == "devis_Pasquier_5.pdf"
    assert client.get("/api/devis/D2026-999").status_code == 404


def test_referentiel(client):
    prods = {p["ref"]: p for p in client.get("/api/referentiel/produits").json()}
    assert prods["VR-SOLAIRE-BUB-08"]["eligible_rge"] is False
    assert prods["PVC-FEN-CONF-04"]["eligible_rge"] is True
    assert len(client.get("/api/referentiel/regles").json()) == 9


@pytest.mark.parametrize("question, intention", [
    ("Où en est le devis D2026-018 ?", "devis"),
    ("devis D98", "devis"),
    ("Quels devis de Mme Pasquier posent problème ?", "client"),
    ("La porte d'entrée alu est-elle éligible à la TVA à 5,5 % ?", "produit"),
    ("Combien je perds hors accord fournisseur ?", "accords"),
    ("Chiffre d'affaires encaissé ?", "ca"),
    ("Quelles poses ont dépassé ?", "poses"),
    ("Quels devis sont à risque sur la TVA ?", "risques"),
])
def test_questions_routees(client, question, intention):
    r = client.post("/api/question", json={"question": question}).json()
    assert r["methode"] == "requete_nommee" and r["intention"] == intention and r["reponse"]


def test_question_inconnue_sans_llm(client):
    r = client.post("/api/question", json={"question": "quel temps fait-il ?"}).json()
    assert r["methode"] == "aide" and r["exemples"]


def test_cycle_pre_devis(client):
    r = client.post("/api/pre-devis", json={"texte": "Mme Chauvin, appartement, 2 fenêtres pvc 2v et 3 VR élec"})
    assert r.status_code == 201
    pd = r.json()
    assert pd["statut"] == "brouillon" and pd["client_nom"] == "Mme Chauvin"
    assert all(l["tva_pct"] is None for l in pd["calcul"]["lignes"])          # âge du logement inconnu
    assert client.post(f"/api/pre-devis/{pd['id']}/valider").status_code == 409  # refus : TVA non déterminée
    pd = client.patch(f"/api/pre-devis/{pd['id']}", json={"faits": {"logement_plus_2_ans": True}}).json()
    assert {l["tva_pct"] for l in pd["calcul"]["lignes"]} == {5.5}
    assert client.post(f"/api/pre-devis/{pd['id']}/valider").json()["statut"] == "valide"
    assert client.patch(f"/api/pre-devis/{pd['id']}", json={"faits": {}}).status_code == 409


def test_graphe_voisinage_sans_neo4j(client):
    g = client.get("/api/graphe/voisinage", params={"id": "D2026-018"}).json()
    labels = {n["label"] for n in g["noeuds"]}
    assert {"Devis", "Client", "ProduitBruno", "DevisPDF"} <= labels and len(g["liens"]) <= 150
    assert client.get("/api/graphe/voisinage", params={"id": "inconnu"}).status_code == 404


def test_cors_vercel(client):
    r = client.options("/api/sante", headers={"Origin": "https://copilote-michel.vercel.app",
                                              "Access-Control-Request-Method": "GET"})
    assert r.headers.get("access-control-allow-origin") == "https://copilote-michel.vercel.app"
