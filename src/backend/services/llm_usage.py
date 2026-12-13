"""Extraction des tokens renvoyés par les API compatibles OpenAI.
Si usage absent, estimation prudente, signalée comme telle dans les logs.
"""
import json


def token_usage(response: dict, payload: dict) -> dict:
    usage = response.get("usage") or {}
    input_tokens = usage.get("prompt_tokens")
    output_tokens = usage.get("completion_tokens")
    if input_tokens is not None and output_tokens is not None:
        return {"input_tokens": max(0, int(input_tokens)),
                "output_tokens": max(0, int(output_tokens)), "estimated": False}
    messages = payload.get("messages", [])
    prompt = json.dumps(messages, ensure_ascii=False)
    try:
        content = response["choices"][0]["message"].get("content") or ""
    except (IndexError, KeyError, TypeError):
        content = ""
    # Estimation grossière pour fournisseurs ne renvoyant pas usage.
    return {"input_tokens": max(1, len(prompt) // 4),
            "output_tokens": max(1, len(content) // 4), "estimated": True}
