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
    ("Combien je perds hors accord fournisseur ?", "remises"),
    ("Quel fournisseur a un accord actif ?", "accords"),
    ("Quelle TVA pour la baie alu des Gaudin ?", "tva"),
    ("Qu'est-ce que j'ai à faire aujourd'hui ?", "brief"),
    ("Chiffre d'affaires encaissé ?", "ca"),
    ("Quelles poses ont dépassé ?", "poses"),
    ("Quels devis sont à risque sur la TVA ?", "risques"),
])
def test_questions_routees(client, question, intention):
    r = client.post("/api/question", json={"question": question}).json()
    assert r["methode"] == "requete_nommee" and r["intention"] == intention and r["reponse"]
    assert r["sources"], "toute réponse doit citer au moins une source"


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


def test_tva_gaudin_citee_comme_dans_le_kit(client):
    r = client.post("/api/question", json={"question": "Quelle TVA pour la baie alu des Gaudin ?"}).json()
    assert "5,5 %" in r["reponse"] and "1978" in r["reponse"]
    assert any("RGE-BAIE-02" in s for s in r["sources"]) and any("note_01.txt" in s for s in r["sources"])


def test_alertes_metier(client):
    al = client.get("/api/alertes/metier").json()
    types = {a["type"] for a in al}
    assert {"accord_expire", "devis_sans_reponse", "pre_devis_a_valider"} <= types
    k_line = next(a for a in al if a["cle"] == "K-Line")
    assert "17 jours" in k_line["titre"] and k_line["source"].endswith("Accords_Fournisseurs")
    assert all(a["jours"] > 10 for a in al if a["type"] == "devis_sans_reponse")
    assert al[0]["gravite"] == 1


def test_brief_et_dashboard(client):
    b = client.get("/api/brief").json()
    assert "Relances à faire" in b["texte"] and b["sources"]
    d = client.get("/api/dashboard").json()
    p = d["previsionnel"]
    assert p["previsionnel_ht"] == round(p["signe_ht"] + p["en_cours_ht"] * p["taux_signature"], 2) or \
        abs(p["previsionnel_ht"] - (p["signe_ht"] + p["en_cours_ht"] * p["taux_signature"])) < 300
    assert d["chantiers_semaine"]["poses"] and d["chantiers_semaine"]["source"]


def test_duree_pre_devis_mesuree(client):
    r = client.post("/api/pre-devis", json={"texte": "M. Hamon, maison de 1985, 2 portes-fenêtres pvc"}).json()
    assert 0 <= r["duree_ms"] < 5000 and r["methode"] == "regles"


def test_patch_lignes_hors_catalogue_refuse(client):
    pid = client.post("/api/pre-devis", json={"texte": "M. Hamon, maison de 1985, 1 baie alu"}).json()["id"]
    r = client.patch(f"/api/pre-devis/{pid}", json={"lignes": [{"libelle": "Piscine", "quantite": 1}]})
    assert r.status_code == 422


def test_module6_referentiel_trace_et_recalcule(client):
    """Bruno change le seuil d'une règle : journal, alerte « règle modifiée », moteur recalculé, puis retour arrière."""
    prod = {p["ref"]: p for p in client.get("/api/referentiel/produits").json()}
    assert prod["VR-SOLAIRE-BUB-08"]["eligible_rge"] is False
    r = client.patch("/api/referentiel/regles/RGE-VOLET-04", json={"seuil": "Delta R >= 0.22 m²K/W"})
    assert r.status_code == 200
    prod = {p["ref"]: p for p in client.get("/api/referentiel/produits").json()}
    assert prod["VR-SOLAIRE-BUB-08"]["eligible_rge"] is True               # 0,22 >= 0,22 : devient éligible
    assert any(a["type"] == "regle_modifiee" for a in client.get("/api/alertes/metier").json())
    assert client.get("/api/referentiel/journal").json()[0]["cle"] == "RGE-VOLET-04"
    client.patch("/api/referentiel/regles/RGE-VOLET-04", json={"seuil": "Delta R > 0.22 m²K/W"})
    assert client.patch("/api/referentiel/regles/RGE-VOLET-04", json={"seuil": "n'importe quoi"}).status_code == 422
    assert client.patch("/api/referentiel/produits/INCONNU", json={"uw": 1.2}).status_code == 404
    assert client.patch("/api/referentiel/fournisseurs/K-Line", json={"remise_pct": 80}).status_code == 422


def test_agent_a_outils(client, monkeypatch):
    """L'agent appelle des outils puis soumet ; le chiffrage final est refait par le code."""
    from extract import llm
    tours = iter([
        {"content": None, "tool_calls": [{"id": "1", "function": {"name": "catalogue", "arguments": "{}"}}]},
        {"content": None, "tool_calls": [{"id": "2", "function": {"name": "regle_tva", "arguments":
            '{"libelle": "Fenêtre PVC 2 vantaux", "faits": {"type_local": "habitation", "logement_plus_2_ans": true}}'}}]},
        {"content": None, "tool_calls": [{"id": "3", "function": {"name": "soumettre_pre_devis", "arguments":
            '{"client_nom": "Mme Chauvin", "faits": {"type_local": "habitation", "logement_plus_2_ans": true}, '
            '"lignes": [{"libelle": "Fenêtre PVC 2 vantaux", "quantite": 3}, {"libelle": "Jacuzzi", "quantite": 1}], '
            '"questions": []}'}}]},
    ])
    monkeypatch.setattr(llm, "chat", lambda messages, tools, **kw: next(tours))
    pd = client.post("/api/pre-devis", json={"texte": "Mme Chauvin, maison ancienne, 3 fenêtres pvc"}).json()
    assert pd["methode"] == "agent"
    assert [t["outil"] for t in pd["faits"]["trace_agent"]] == ["catalogue", "regle_tva", "soumettre_pre_devis"]
    assert [l["libelle"] for l in pd["calcul"]["lignes"]] == ["Fenêtre PVC 2 vantaux"]   # libellé inventé écarté
    assert "produit hors tarifs : Jacuzzi" in pd["questions"]
    assert pd["calcul"]["lignes"][0]["tva_pct"] == 5.5 and pd["statut"] == "brouillon"


def test_evaluation_10_questions(client):
    """Preuve rejouable : 10 questions de Bruno, réponses justes ET sourcées."""
    from eval.run import main
    justes, sourcees = main([], ecrire=False)
    assert (justes, sourcees) == (10, 10)


def test_notation_tolere_la_mise_en_forme_du_llm():
    from eval.run import noter
    q = {"attendu": ["envoye", "2 733,41"], "source": "ligne 21"}
    assert noter("Le devis est **envoyé**, perte de 2\u202f733,41 €", ["SUIVI, Ligne 21"], q) == (True, True)
    assert noter("Le devis est signé", [], q) == (False, False)
