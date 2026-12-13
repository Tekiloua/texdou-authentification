"""Transport des requêtes IA aux fournisseurs compatibles OpenAI.

Le transport prend un instantané (fournisseur, URL, modèle) pour chaque requête.
Ollama fonctionne sans clé API, OpenRouter utilise OPENROUTER_API_KEY.
"""
import asyncio
import os
import httpx
from src.backend.services.model_config_service import get_models


def headers(provider: str) -> dict[str, str]:
    result = {"Content-Type": "application/json"}
    if provider == "openrouter":
        key = os.getenv("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("OPENROUTER_API_KEY manquant")
        result["Authorization"] = f"Bearer {key}"
        result["HTTP-Referer"] = os.getenv("APP_URL", "http://localhost:8000")
        result["X-Title"] = os.getenv("APP_NAME", "TEXDOU")
    elif provider != "ollama":
        raise ValueError(f"Fournisseur inconnu : {provider}")
    return result


async def post_compatible(url: str, provider: str, payload: dict, timeout: float = 120.0) -> dict:
    """Relance les erreurs temporaires (pas les erreurs de modèle ou validation)."""
    async with httpx.AsyncClient(timeout=timeout, trust_env=(provider != "ollama")) as client:
        for attempt in range(4):
            try:
                response = await client.post(url, json=payload, headers=headers(provider))
                if response.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                    await asyncio.sleep(2 ** attempt)
                    continue
                response.raise_for_status()
                return response.json()
            except (httpx.TransportError, httpx.TimeoutException):
                if attempt == 3:
                    raise
                await asyncio.sleep(2 ** attempt)
    raise RuntimeError("Échec après plusieurs tentatives du fournisseur IA")


async def request_usage(usage: str, payload: dict, timeout: float = 120.0) -> dict:
    cfg = get_models()[usage]
    return await post_compatible(
        cfg["api_url"], cfg["provider"], {**payload, "model": cfg["model_id"]}, timeout
    )


def vectors(data: dict, expected: int) -> list[list[float]]:
    ordered = sorted(data["data"], key=lambda item: item.get("index", 0))
    if len(ordered) != expected:
        raise RuntimeError("Nombre de vecteurs différent du nombre de textes")
    result = [item["embedding"] for item in ordered]
    if any(not isinstance(v, list) or not v for v in result):
        raise RuntimeError("Réponse d'embeddings invalide")
    return result
