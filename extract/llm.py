"""Client LLM minimal, indépendant du fournisseur, avec cache disque.

Choix par défaut : GPT-6.2 Sol (OpenAI), meilleur rapport qualité/prix en décembre 2026
(voir docs/CHOIX-LLM.md). Tout fournisseur compatible « OpenAI Chat Completions »
fonctionne en changeant 3 variables : OpenAI, Gemini, Mistral, OpenRouter, Ollama...
Anthropic (Claude) est géré nativement.

    LLM_PROVIDER = openai | anthropic          (défaut openai)
    LLM_MODEL    = gpt-6.2-sol                 (défaut)
    LLM_BASE_URL = https://api.openai.com/v1   (défaut ; à changer pour Gemini/Mistral/Ollama)
    LLM_API_KEY  = ...

Optimisations :
- cache : une même entrée (prompt + image + modèle) n'est jamais payée deux fois ;
- sortie JSON imposée et validée côté Python ;
- aucune dépendance SDK : un seul appel HTTP via httpx.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(os.getenv("LLM_CACHE_DIR", ROOT / "data" / "cache_llm"))
DEFAULTS = {
    "openai": ("gpt-6.2-sol", "https://api.openai.com/v1"),
    "anthropic": ("claude-sonnet-5-5", "https://api.anthropic.com/v1"),
}


class LLMIndisponible(RuntimeError):
    """Pas de clé configurée : l'appelant bascule sur son mode déterministe."""


def config() -> dict:
    provider = os.getenv("LLM_PROVIDER", "openai").lower()
    model, base = DEFAULTS.get(provider, DEFAULTS["openai"])
    return dict(provider=provider, model=os.getenv("LLM_MODEL") or model,
                base_url=(os.getenv("LLM_BASE_URL") or base).rstrip("/"),
                api_key=os.getenv("LLM_API_KEY", ""))


def disponible() -> bool:
    return bool(config()["api_key"])


def _image_b64(path: Path) -> tuple[str, str]:
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return mime, base64.b64encode(path.read_bytes()).decode()


def complete_json(system: str, user: str, image: Path | None = None, timeout: float = 120) -> dict:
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
        return json.loads(cache_file.read_text(encoding="utf-8"))

    if cfg["provider"] == "anthropic":
        content = [{"type": "text", "text": user}]
        if image:
            mime, data = _image_b64(image)
            content.insert(0, {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
        r = httpx.post(f"{cfg['base_url']}/messages", timeout=timeout,
                       headers={"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"},
                       json={"model": cfg["model"], "max_tokens": 4000, "system": system,
                             "messages": [{"role": "user", "content": content}]})
        r.raise_for_status()
        texte = "".join(b.get("text", "") for b in r.json()["content"])
    else:
        content = [{"type": "text", "text": user}]
        if image:
            mime, data = _image_b64(image)
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}})
        r = httpx.post(f"{cfg['base_url']}/chat/completions", timeout=timeout,
                       headers={"Authorization": f"Bearer {cfg['api_key']}"},
                       json={"model": cfg["model"], "response_format": {"type": "json_object"},
                             "messages": [{"role": "system", "content": system},
                                          {"role": "user", "content": content}]})
        r.raise_for_status()
        texte = r.json()["choices"][0]["message"]["content"]

    data = json.loads(_extraire_json(texte))
    CACHE.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def _extraire_json(texte: str) -> str:
    """Tolère un éventuel bloc ```json ... ``` autour de la réponse."""
    t = texte.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1].rsplit("```", 1)[0]
    debut, fin = t.find("{"), t.rfind("}")
    return t[debut:fin + 1] if debut >= 0 else t


def chat(messages: list[dict], tools: list[dict], timeout: float = 120) -> dict:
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
    r = httpx.post(f"{cfg['base_url']}/chat/completions", timeout=timeout,
                   headers={"Authorization": f"Bearer {cfg['api_key']}"},
                   json={"model": cfg["model"], "messages": messages, "tools": tools, "tool_choice": "auto"})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]
