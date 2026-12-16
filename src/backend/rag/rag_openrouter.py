"""
rag_openrouter.py
─────────────────
Logique isolée pour appeler l'API OpenRouter.
On reconstruit l'historique complet de la conversation à chaque appel
(stateless côté LLM, la mémoire est dans la BDD).

Support proxy : si les variables d'environnement HTTPS_PROXY / HTTP_PROXY
sont définies, elles sont automatiquement utilisées par httpx.
"""

import os
import logging
import httpx
# from dotenv import load_dotenv
from src.backend import config  # noqa: F401

# load_dotenv()

logger = logging.getLogger(__name__)

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1/chat/completions"
from src.backend.services.model_config_service import get_models
from src.backend.services.model_transport import headers, prepare_payload, normalize_response
from src.backend.services.llm_usage import token_usage

# Prompt système RAG strict : le modèle ne doit répondre qu'à partir du
# contexte fourni (extrait de la base de connaissance ChromaDB), jamais
# depuis ses connaissances générales.
SYSTEM_PROMPT_RAG = os.getenv(
    "OPENROUTER_SYSTEM_PROMPT_RAG",
    "Tu es un assistant virtuel qui répond UNIQUEMENT à partir du contexte fourni "
    "ci-dessous, extrait de la base de connaissance documentaire. "
    "Règles strictes :\n"
    "- N'utilise JAMAIS tes connaissances générales, même si tu penses connaître la réponse.\n"
    "- Si l'information demandée n'est pas dans le contexte, réponds explicitement que "
    "tu ne trouves pas cette information dans les documents disponibles. N'invente rien.\n"
    "- Cite la source (nom du document) quand c'est pertinent.\n"
    "- Réponds en Markdown, de façon claire et structurée.\n\n"
    "- N'invente rien du tous\n\n"
    "Contexte :\n{context}",
)

# Prompt utilisé quand la base de connaissance est vide ou qu'aucun chunk
# pertinent n'a été trouvé pour la question — le modèle doit le dire
# explicitement plutôt que de répondre depuis ses connaissances générales.
SYSTEM_PROMPT_NO_CONTEXT = os.getenv(
    "OPENROUTER_SYSTEM_PROMPT_NO_CONTEXT",
    "Tu es un assistant virtuel branché sur une base de connaissance documentaire. "
    "Aucun document pertinent n'a été trouvé pour cette question. "
    "Réponds à l'utilisateur que tu ne disposes d'aucune information sur ce sujet dans "
    "les documents disponibles, sans utiliser tes connaissances générales pour compléter.",
)

# ── Configuration proxy ──────────────────────────────────────────────
# Renseigne HTTPS_PROXY (prioritaire) ou HTTP_PROXY dans ton .env, ex :
# HTTPS_PROXY=http://user:password@proxy-host:port
PROXY_URL = os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or None

# Si ton proxy d'entreprise fait de l'inspection SSL (MITM), renseigne le
# chemin vers le certificat CA à utiliser pour la vérification TLS.
# Sinon laisse SSL_VERIFY à True (comportement par défaut, sécurisé).
_ssl_verify_env = os.getenv("SSL_CERT_PATH")
SSL_VERIFY = _ssl_verify_env if _ssl_verify_env else True


def build_messages_payload(history: list[dict], context: str = "") -> list[dict]:
    """
    Construit la liste de messages à envoyer à OpenRouter en préfixant avec
    le message système adapté :
      - contexte trouvé  -> SYSTEM_PROMPT_RAG (répondre uniquement avec ce contexte)
      - contexte vide    -> SYSTEM_PROMPT_NO_CONTEXT (dire qu'on ne sait pas,
                             jamais improviser depuis les connaissances générales)

    `history` est une liste de dicts {"role": "user"|"assistant", "content": str}
    issus de la BDD (messages déjà sauvegardés + le nouveau message user).
    """
    from src.backend.services.prompt_service import render_prompt
    system_content = (
        render_prompt("rag", context=context) if context else render_prompt("no_context")
    )
    return [{"role": "system", "content": system_content}, *history]


def _build_client_kwargs() -> dict:
    """
    Construit les kwargs pour httpx.AsyncClient, en ajoutant le proxy
    et la config SSL si nécessaire.
    """
    kwargs = {"timeout": 100.0, "verify": SSL_VERIFY}
    if PROXY_URL:
        kwargs["proxy"] = PROXY_URL
    return kwargs


async def call_openrouter(history: list[dict], model: str | None = None, context: str = "", *, model_cfg: dict | None = None) -> dict:
    """
    Envoie l'historique à OpenRouter et retourne la réponse + les infos de consommation.

    Args:
        history: liste ordonnée de {"role": ..., "content": ...}
        model:   identifiant du modèle OpenRouter
        context: bloc de contexte récupéré depuis ChromaDB (rag_retriever.py).
                 Vide -> le modèle répond qu'il n'a pas l'information, jamais
                 depuis ses connaissances générales.

    Returns:
        dict {
            "content": str,            # texte de la réponse de l'assistant
            "input_tokens": int,       # tokens consommés en entrée (prompt)
            "output_tokens": int,      # tokens générés en sortie (completion)
        }

    Raises:
        RuntimeError si l'API répond avec une erreur ou si le proxy est
        inaccessible.
    """
    cfg = model_cfg or get_models()["chat"]
    provider = cfg["provider"]

    payload = {
        "model": model or cfg["model_id"],
        "messages": build_messages_payload(history, context=context),
    }

    request_headers = headers(provider)

    from src.backend.services.model_transport import shared_http_client
    try:
        client = shared_http_client(**(_build_client_kwargs() if provider == "openrouter" else {"timeout": 100.0, "trust_env": False}))
        response = await client.post(cfg["api_url"], json=prepare_payload(cfg["api_url"], provider, payload), headers=request_headers)
    except httpx.ProxyError as e:
        raise RuntimeError(f"Erreur de connexion au proxy : {e}") from e
    except httpx.ConnectError as e:
        raise RuntimeError(f"Impossible de se connecter au fournisseur IA : {e}") from e

    if response.status_code != 200:
        raise RuntimeError(
            f"Erreur fournisseur IA {response.status_code}: {response.text}"
        )

    try:
        data = normalize_response(cfg["api_url"], provider, response.json())
    except ValueError as exc:
        raise RuntimeError("Le fournisseur IA a renvoyé une réponse JSON invalide.") from exc

    # Une réponse HTTP 200 peut contenir content=null (modèle de raisonnement,
    # génération interrompue, sortie sans texte...). Ne jamais transmettre
    # ce NULL à la colonne messages.contenu, qui est NOT NULL.
    try:
        choice = data["choices"][0]
        message = choice["message"]
        content = message.get("content")
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        logger.warning("Réponse IA sans message exploitable : modèle=%s", payload["model"])
        raise RuntimeError("Le fournisseur IA n'a pas renvoyé de message valide.") from exc

    if not isinstance(content, str) or not content.strip():
        finish_reason = choice.get("finish_reason")
        logger.warning(
            "Réponse IA vide : modèle=%s, fournisseur=%s, finish_reason=%s, "
            "usage=%s, reasoning_present=%s, refusal_present=%s",
            payload["model"], provider, finish_reason,
            data.get("usage"), bool(message.get("reasoning")), bool(message.get("refusal")),
        )
        if finish_reason == "length":
            raise RuntimeError(
                "Le modèle IA a atteint sa limite de génération sans produire de texte. "
                "Vérifiez les paramètres du modèle et son budget de raisonnement."
            )
        raise RuntimeError(
            "Le modèle IA n'a renvoyé aucun texte exploitable. "
            "Vérifiez le modèle configuré et les journaux du backend."
        )

    usage = token_usage(data, payload)
    input_tokens = usage["input_tokens"]
    output_tokens = usage["output_tokens"]

    return {
        "content": content,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "estimated": usage["estimated"],
    }