"""Transport des requêtes IA aux fournisseurs compatibles OpenAI.

Le transport prend un instantané (fournisseur, URL, modèle) pour chaque requête.
Ollama fonctionne sans clé API, OpenRouter utilise OPENROUTER_API_KEY.
"""
import asyncio
import os
from urllib.parse import urlsplit
import httpx
from src.backend.services.model_config_service import get_models


_clients: dict[tuple, httpx.AsyncClient] = {}


def shared_http_client(**kwargs) -> httpx.AsyncClient:
    key = tuple(sorted(kwargs.items()))
    client = _clients.get(key)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(**kwargs)
        _clients[key] = client
    return client


async def close_http_clients() -> None:
    clients = list(_clients.values())
    _clients.clear()
    await asyncio.gather(*(client.aclose() for client in clients))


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


def native_kind(url: str, provider: str) -> str | None:
    path = urlsplit(url).path.rstrip("/")
    if provider == "ollama":
        if path.endswith("/api/embed"):
            return "embed"
        if path.endswith("/api/chat"):
            return "chat"
    return None


def prepare_payload(url: str, provider: str, payload: dict) -> dict:
    kind = native_kind(url, provider)
    if kind == "embed":
        return {"model": payload["model"], "input": payload["input"]}
    if kind != "chat":
        return payload
    messages = []
    for original in payload["messages"]:
        message = dict(original)
        if isinstance(message.get("content"), list):
            texts, images = [], []
            for part in message["content"]:
                if part["type"] == "text":
                    texts.append(part["text"])
                elif part["type"] == "image_url":
                    url_value = part["image_url"]["url"]
                    if not url_value.startswith("data:image/") or ";base64," not in url_value:
                        raise ValueError("Ollama natif nécessite une image base64")
                    images.append(url_value.split(";base64,", 1)[1])
                else:
                    raise ValueError("Type de contenu non pris en charge")
            message["content"] = "\n".join(texts)
            if images:
                message["images"] = images
        messages.append(message)
    result = {"model": payload["model"], "messages": messages, "stream": False}
    options = {key: payload[key] for key in ("temperature", "top_p", "seed", "stop") if key in payload}
    if "max_tokens" in payload:
        options["num_predict"] = payload["max_tokens"]
    if options:
        result["options"] = options
    if payload.get("response_format", {}).get("type") == "json_object":
        result["format"] = "json"
    return result


def normalize_response(url: str, provider: str, data: dict) -> dict:
    kind = native_kind(url, provider)
    if kind == "embed":
        return {"data": [{"index": i, "embedding": v} for i, v in enumerate(data["embeddings"])]}
    if kind == "chat":
        result = {"choices": [{"message": data["message"], "finish_reason": data.get("done_reason")}]}
        if "prompt_eval_count" in data and "eval_count" in data:
            result["usage"] = {"prompt_tokens": data["prompt_eval_count"], "completion_tokens": data["eval_count"]}
        return result
    return data


async def post_compatible(url: str, provider: str, payload: dict, timeout: float = 120.0) -> dict:
    """Relance les erreurs temporaires (pas les erreurs de modèle ou validation)."""
    client = shared_http_client(trust_env=(provider != "ollama"))
    for attempt in range(4):
        try:
            response = await client.post(url, json=prepare_payload(url, provider, payload), headers=headers(provider), timeout=timeout)
            if response.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                await asyncio.sleep(2 ** attempt)
                continue
            response.raise_for_status()
            return normalize_response(url, provider, response.json())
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
