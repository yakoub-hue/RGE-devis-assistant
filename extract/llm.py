"""Client LLM du copilote : un seul point d'entrée vers le modèle, avec tout ce qu'il faut autour.

Modèle par défaut : GPT-6 Luna (OpenAI, `gpt-6-luna`), le modèle GPT-6 le plus efficace pour les tâches
ciblées à fort volume : vision (factures scannées), appels d'outils (agents), contexte de 1 M de tokens,
0,10 $ / 0,50 $ par million de tokens (entrée / sortie).

    LLM_PROVIDER         openai | anthropic                  (défaut openai)
    LLM_MODEL            gpt-6-luna                          (défaut ; gpt-6.2-sol pour plus de qualité)
    LLM_BASE_URL         https://api.openai.com/v1           (Gemini, Mistral, OpenRouter, Ollama : compatibles)
    LLM_API_KEY          clé (jamais dans le dépôt : .env local, variables Render)
    LLM_REASONING_EFFORT none | low | medium | high          (facultatif ; « low » suffit ici)
    LLM_PRIX_ENTREE / LLM_PRIX_SORTIE   $ par million de tokens, pour le suivi des coûts

Ce que la couche garantit :
- cache disque : une même entrée (tâche + prompt + image + modèle) n'est jamais payée deux fois ;
- relances automatiques (429, 5xx, coupure réseau) avec attente exponentielle ;
- sortie JSON imposée et relue côté Python ;
- journal de chaque appel (tâche, tokens, coût estimé, durée, cache) dans la table `llm_appel` ;
- sans clé : LLMIndisponible, et chaque appelant a un repli déterministe.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(os.getenv("LLM_CACHE_DIR", ROOT / "data" / "cache_llm"))
DEFAULTS = {
    "openai": ("gpt-6-luna", "https://api.openai.com/v1"),
    "anthropic": ("claude-sonnet-5-5", "https://api.anthropic.com/v1"),
}
PRIX_DEFAUT = {"gpt-6-luna": (0.10, 0.50), "gpt-6.2-sol": (2.0, 10.0)}   # $ / 1M tokens (entrée, sortie)
RELANCES = 3


class LLMIndisponible(RuntimeError):
    """Pas de clé configurée : l'appelant bascule sur son mode déterministe."""


def config() -> dict:
    provider = os.getenv("LLM_PROVIDER", "openai").lower()
    model, base = DEFAULTS.get(provider, DEFAULTS["openai"])
    model = os.getenv("LLM_MODEL") or model
    pe, ps = PRIX_DEFAUT.get(model, (0.0, 0.0))
    return dict(provider=provider, model=model,
                base_url=(os.getenv("LLM_BASE_URL") or base).rstrip("/"),
                api_key=os.getenv("LLM_API_KEY", ""),
                effort=os.getenv("LLM_REASONING_EFFORT") or None,
                prix_entree=float(os.getenv("LLM_PRIX_ENTREE") or pe),
                prix_sortie=float(os.getenv("LLM_PRIX_SORTIE") or ps))


def disponible() -> bool:
    return bool(config()["api_key"])


# ------------------------------------------------------------------ journal des appels (coûts, latence)
_en_attente: list[dict] = []
_verrou = threading.Lock()


def journaliser(tache: str, cfg: dict, usage: dict | None, duree_ms: float, cache: bool, ok: bool = True,
                erreur: str | None = None):
    """Met l'appel en file d'attente. L'écriture en base se fait par vider_journal(), HORS de toute transaction
    en cours (SQLite n'accepte qu'un écrivain à la fois : écrire ici bloquerait le pipeline)."""
    u = usage or {}
    t_in = u.get("prompt_tokens") or u.get("input_tokens") or 0
    t_out = u.get("completion_tokens") or u.get("output_tokens") or 0
    cout = (t_in * cfg["prix_entree"] + t_out * cfg["prix_sortie"]) / 1e6
    with _verrou:
        _en_attente.append(dict(horodatage=datetime.now().isoformat(timespec="seconds"), tache=tache,
                                modele=cfg["model"], tokens_entree=t_in, tokens_sortie=t_out,
                                cout_usd=round(cout, 6), duree_ms=round(duree_ms), cache=cache, ok=ok,
                                erreur=(erreur or "")[:200] or None))


def vider_journal() -> int:
    """Écrit les appels en attente dans `llm_appel`. Ne lève jamais d'exception (le suivi ne doit rien casser)."""
    with _verrou:
        lot = list(_en_attente)
        _en_attente.clear()
    if not lot:
        return 0
    try:
        from sqlalchemy import insert

        from db.schema import get_engine, llm_appel
        with get_engine().begin() as cx:
            cx.execute(insert(llm_appel), lot)
        return len(lot)
    except Exception:  # noqa: BLE001 - on remet en file pour la prochaine fois
        with _verrou:
            _en_attente[:0] = lot
        return 0


# ------------------------------------------------------------------ transport : relances + erreurs claires
def _post(url: str, headers: dict, payload: dict, timeout: float) -> dict:
    derniere = None
    for essai in range(RELANCES):
        try:
            r = httpx.post(url, headers=headers, json=payload, timeout=timeout)
            if r.status_code in (429, 500, 502, 503, 504):
                derniere = httpx.HTTPStatusError(f"{r.status_code} {r.text[:200]}", request=r.request, response=r)
                time.sleep(min(2 ** essai, 8))
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"LLM {r.status_code} : {r.text[:300]}")
            return r.json()
        except (httpx.TimeoutException, httpx.TransportError) as e:
            derniere = e
            time.sleep(min(2 ** essai, 8))
    raise RuntimeError(f"LLM injoignable après {RELANCES} essais : {derniere}")


def _openai_payload(cfg: dict, messages: list[dict], outils: bool = False, **extra) -> dict:
    p = {"model": cfg["model"], "messages": messages, **extra}
    if outils:
        # Constaté en réel (17/12/2026) : sur /v1/chat/completions, GPT-6 refuse les outils avec un raisonnement
        # actif (« use /v1/responses or set reasoning_effort to 'none' »). Les agents tournent donc sans raisonnement :
        # le calcul n'est de toute façon pas fait par le modèle mais par le moteur de règles.
        effort = os.getenv("LLM_REASONING_EFFORT_OUTILS", "none" if cfg["model"].startswith("gpt-6") else "")
        if effort:
            p["reasoning_effort"] = effort
    elif cfg["effort"]:
        p["reasoning_effort"] = cfg["effort"]
    return p


def _image_b64(path: Path) -> tuple[str, str]:
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return mime, base64.b64encode(path.read_bytes()).decode()


# ------------------------------------------------------------------ appels
def complete_json(system: str, user: str, image: Path | None = None, timeout: float = 120,
                  tache: str = "general") -> dict:
    """Appelle le LLM et renvoie un dict JSON. Lève LLMIndisponible si aucune clé."""
    cfg = config()
    if not cfg["api_key"]:
        raise LLMIndisponible("LLM_API_KEY vide")

    h = hashlib.sha256()
    for part in (cfg["provider"], cfg["model"], system, user):
        h.update(part.encode())
    if image:
        h.update(image.read_bytes())
    cache_file = CACHE / f"{h.hexdigest()[:24]}.json"
    if cache_file.exists():
        journaliser(tache, cfg, None, 0, cache=True)
        return json.loads(cache_file.read_text(encoding="utf-8"))

    debut = time.perf_counter()
    try:
        if cfg["provider"] == "anthropic":
            content = [{"type": "text", "text": user}]
            if image:
                mime, data = _image_b64(image)
                content.insert(0, {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
            rep = _post(f"{cfg['base_url']}/messages",
                        {"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"},
                        {"model": cfg["model"], "max_tokens": 4000, "system": system,
                         "messages": [{"role": "user", "content": content}]}, timeout)
            texte = "".join(b.get("text", "") for b in rep["content"])
        else:
            content = [{"type": "text", "text": user}]
            if image:
                mime, data = _image_b64(image)
                content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}})
            rep = _post(f"{cfg['base_url']}/chat/completions", {"Authorization": f"Bearer {cfg['api_key']}"},
                        _openai_payload(cfg, [{"role": "system", "content": system},
                                              {"role": "user", "content": content}],
                                        response_format={"type": "json_object"}), timeout)
            texte = rep["choices"][0]["message"]["content"]
        data = json.loads(_extraire_json(texte))
    except Exception as e:
        journaliser(tache, cfg, None, (time.perf_counter() - debut) * 1000, cache=False, ok=False, erreur=str(e))
        raise
    journaliser(tache, cfg, rep.get("usage"), (time.perf_counter() - debut) * 1000, cache=False)
    CACHE.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def chat(messages: list[dict], tools: list[dict], timeout: float = 120, tache: str = "agent") -> dict:
    """Un tour de conversation avec appel d'outils (format OpenAI « tools », compatible Gemini/Mistral/OpenRouter).

    Renvoie le message de l'assistant : {"content": ..., "tool_calls": [...]}. Pas de cache : chaque tour
    dépend des résultats d'outils précédents. Lève LLMIndisponible sans clé, NotImplementedError pour Anthropic
    (l'appelant bascule alors sur l'extraction simple).
    """
    cfg = config()
    if not cfg["api_key"]:
        raise LLMIndisponible("LLM_API_KEY vide")
    if cfg["provider"] == "anthropic":
        raise NotImplementedError("agent à outils : format OpenAI uniquement")
    debut = time.perf_counter()
    try:
        rep = _post(f"{cfg['base_url']}/chat/completions", {"Authorization": f"Bearer {cfg['api_key']}"},
                    _openai_payload(cfg, messages, outils=True, tools=tools, tool_choice="auto"), timeout)
    except Exception as e:
        journaliser(tache, cfg, None, (time.perf_counter() - debut) * 1000, cache=False, ok=False, erreur=str(e))
        raise
    journaliser(tache, cfg, rep.get("usage"), (time.perf_counter() - debut) * 1000, cache=False)
    return rep["choices"][0]["message"]


def _extraire_json(texte: str) -> str:
    """Tolère un éventuel bloc ```json ... ``` autour de la réponse."""
    t = texte.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1].rsplit("```", 1)[0]
    debut, fin = t.find("{"), t.rfind("}")
    return t[debut:fin + 1] if debut >= 0 else t
