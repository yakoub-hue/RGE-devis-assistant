"""Intégration du LLM (GPT-6 Luna) : transport, journal des coûts, agent de questions. Sans réseau : LLM simulé."""
import json

import httpx
import pytest


@pytest.fixture()
def cle_factice(monkeypatch, tmp_path):
    from extract import llm
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_MODEL", "gpt-6-luna")
    monkeypatch.setattr(llm, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    return llm


def _reponse(code, corps):
    return httpx.Response(code, json=corps, request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions"))


def test_config_par_defaut_gpt6_luna(monkeypatch):
    from extract import llm
    monkeypatch.delenv("LLM_MODEL", raising=False)
    c = llm.config()
    assert c["model"] == "gpt-6-luna" and (c["prix_entree"], c["prix_sortie"]) == (0.10, 0.50)


def test_relances_puis_succes_cache_et_journal(base, cle_factice, monkeypatch):
    llm = cle_factice
    envoyes = []
    reponses = iter([_reponse(429, {"error": "rate"}), _reponse(503, {"error": "busy"}),
                     _reponse(200, {"choices": [{"message": {"content": '```json\n{"ok": 1}\n```'}}],
                                    "usage": {"prompt_tokens": 1000, "completion_tokens": 200}})])

    def faux_post(url, headers, json, timeout):
        envoyes.append(json)
        return next(reponses)
    monkeypatch.setattr(llm.httpx, "post", faux_post)
    monkeypatch.setenv("LLM_REASONING_EFFORT", "low")
    assert llm.complete_json("sys", "user", tache="test_relances") == {"ok": 1}
    assert len(envoyes) == 3 and envoyes[-1]["model"] == "gpt-6-luna" and envoyes[-1]["reasoning_effort"] == "low"
    assert envoyes[-1]["response_format"] == {"type": "json_object"}
    assert llm.complete_json("sys", "user", tache="test_relances") == {"ok": 1}   # 2e fois : cache, pas d'appel
    assert len(envoyes) == 3
    assert llm.vider_journal() == 2
    from sqlalchemy import text
    with base.connect() as cx:
        rows = cx.execute(text("SELECT cache, tokens_entree, cout_usd FROM llm_appel WHERE tache = 'test_relances' "
                               "ORDER BY id")).all()
    assert [bool(r[0]) for r in rows] == [False, True]
    assert rows[0][1] == 1000 and rows[0][2] == pytest.approx((1000 * 0.10 + 200 * 0.50) / 1e6)


def test_erreur_definitive_journalisee(base, cle_factice, monkeypatch):
    llm = cle_factice
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: _reponse(401, {"error": "bad key"}))
    with pytest.raises(RuntimeError, match="401"):
        llm.complete_json("sys", "autre", tache="test_erreur")
    llm.vider_journal()
    from sqlalchemy import text
    with base.connect() as cx:
        assert cx.execute(text("SELECT ok FROM llm_appel WHERE tache = 'test_erreur'")).scalar() in (False, 0)


@pytest.fixture()
def client(base):
    from fastapi.testclient import TestClient

    from api.main import app
    return TestClient(app)


def test_agent_questions_sources_issues_des_outils(client, cle_factice, monkeypatch):
    """Question hors requêtes nommées : le LLM choisit l'outil, rédige ; les sources viennent de l'outil."""
    llm = cle_factice
    tours = iter([
        {"content": None, "tool_calls": [{"id": "a", "function": {"name": "chiffre_affaires", "arguments": "{}"}}]},
        {"content": "Vous avez signé 157 238 € HT depuis janvier.", "tool_calls": None},
    ])
    vus = []

    def faux_chat(messages, tools, **kw):
        vus.append([t["function"]["name"] for t in tools])
        return next(tours)
    monkeypatch.setattr(llm, "chat", faux_chat)
    r = client.post("/api/question", json={"question": "J'ai signé pour combien depuis janvier ?"}).json()
    assert r["methode"] == "agent" and "157 238" in r["reponse"]
    assert r["outils"] == [{"outil": "chiffre_affaires", "arguments": {}}]
    assert any("SUIVI DEVIS" in s for s in r["sources"])
    assert "graphe_cypher" not in vus[0]                    # pas de Neo4j : pas d'outil graphe proposé


def test_agent_questions_sans_outil_signale(client, cle_factice, monkeypatch):
    llm = cle_factice
    monkeypatch.setattr(llm, "chat", lambda m, t, **kw: {"content": "Bonjour !", "tool_calls": None})
    r = client.post("/api/question", json={"question": "Bonjour, ça va ?"}).json()
    assert r["methode"] == "agent" and r["sources"] == [] and "avertissement" in r


def test_route_ia(client):
    ia = client.get("/api/ia").json()
    assert ia["modele"] and "par_tache" in ia and ia["garde_fous"]


def test_pipeline_repli_si_le_llm_echoue(cle_factice, monkeypatch, tmp_path):
    """Une erreur du modèle (clé refusée, réponse illisible) ne bloque jamais le pipeline."""
    from pathlib import Path

    from extract import factures, notes
    llm = cle_factice
    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("LLM 400")))
    scan = next(Path("data/raw/3-Donnees-Ateliers-Michel-FICTIF/03-Factures-fournisseurs-scannees").glob("*0156.jpg"))
    data, methode, _ = factures.extraire(scan)
    assert methode == "verite_terrain" and data["numero"] == "FA4288"
    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: {"numero": "X", "date": "31/02", "lignes": [["a", "b", 1, 2]]})
    assert factures.extraire(scan)[1] == "verite_terrain"           # date illisible -> repli
    ext, m = notes.extraire("Mme Pasquier, 4 fenêtres pvc 2v", ["Fenêtre PVC 2 vantaux"], ["Mme Pasquier"],
                            {"Mme Pasquier": "particulier"})
    assert m == "llm" or m == "regles"


def test_outils_sans_raisonnement_pour_gpt6(cle_factice, monkeypatch):
    """Erreur réelle de l'API : outils + reasoning_effort refusés sur chat/completions -> 'none' pour les agents."""
    llm = cle_factice
    monkeypatch.setenv("LLM_REASONING_EFFORT", "low")
    envoyes = []

    def faux_post(url, headers, json, timeout):
        envoyes.append(json)
        return _reponse(200, {"choices": [{"message": {"content": '{"ok": 1}', "tool_calls": None}}]})
    monkeypatch.setattr(llm.httpx, "post", faux_post)
    llm.chat([{"role": "user", "content": "x"}], [{"type": "function", "function": {"name": "f", "parameters": {}}}])
    assert envoyes[-1]["reasoning_effort"] == "none"
    llm.complete_json("s", "u-unique-outils", tache="t")
    assert envoyes[-1]["reasoning_effort"] == "low"
