from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from urllib.parse import urlsplit
import ipaddress


Usage = Literal["chat", "embedding", "chunking", "vision", "regression", "vision_regression"]


class ModeleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    usage: Usage
    provider: str
    model_id: str
    api_url: str
    updated_at: datetime | None = None


class ModeleUpdate(BaseModel):
    provider: Literal["openrouter", "ollama"] = "openrouter"
    model_id: str = Field(min_length=3, max_length=255, pattern=r"^[A-Za-z0-9._:/+-]+$")
    api_url: str = Field(min_length=12, max_length=2048)
    confirm_embedding: bool = False

    @field_validator("api_url")
    @classmethod
    def validate_api_url(cls, value: str) -> str:
        url = value.strip()
        parsed = urlsplit(url)
        if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("URL HTTP(S) valide sans identifiants ni fragment requise")
        # La validation spécifique au fournisseur est appliquée après validation Pydantic.
        return url

    @classmethod
    def validate_provider_url(cls, provider: str, url: str) -> None:
        parsed = urlsplit(url)
        if provider == "openrouter":
            if parsed.scheme != "https":
                raise ValueError("OpenRouter nécessite HTTPS")
            host = parsed.hostname or ""
            if host != "openrouter.ai":
                raise ValueError("L'URL OpenRouter doit pointer vers openrouter.ai")
        else:
            # Ollama local ou distant : HTTP autorisé uniquement pour réseau privé.
            host = parsed.hostname or ""
            try:
                ip = ipaddress.ip_address(host)
                local = not ip.is_global
            except ValueError:
                local = host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal"))
            if parsed.scheme == "http" and not local:
                raise ValueError("Ollama distant public nécessite HTTPS")
        path = parsed.path.rstrip("/")
        if not (path.endswith("/chat/completions") or path.endswith("/embeddings") or (provider == "ollama" and path.endswith(("/api/chat", "/api/embed")))):
            raise ValueError("Endpoint IA incompatible avec le fournisseur")

    @model_validator(mode="after")
    def check_provider_endpoint(self):
        self.validate_provider_url(self.provider, self.api_url)
        path = urlsplit(self.api_url).path.rstrip("/")
        return self


class ModeleBatchUpdate(BaseModel):
    changes: dict[Usage, ModeleUpdate] = Field(min_length=1, max_length=6)
    confirm_embedding: bool = False



class RagIndexStatus(BaseModel):
    active_collection: str
    indexed_embedding_model: str
    configured_embedding_model: str
    indexed_embedding_url: str
    configured_embedding_url: str
    needs_reindex: bool
    total_chunks: int
    latest_job: dict | None = None


def validate_usage_endpoint(usage: str, payload: ModeleUpdate) -> None:
    path = urlsplit(payload.api_url).path.rstrip("/")
    endpoints = ("/embeddings",) if usage == "embedding" else ("/chat/completions",)
    if payload.provider == "ollama":
        endpoints += ("/api/embed",) if usage == "embedding" else ("/api/chat",)
    if not path.endswith(endpoints):
        raise ValueError(f"L'usage {usage} nécessite un endpoint parmi {', '.join(endpoints)}")


class ModeleTest(ModeleUpdate):
    usage: Usage
