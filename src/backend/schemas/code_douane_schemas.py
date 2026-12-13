from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class _Named(BaseModel):
    """Champs communs : numéro + intitulé (mêmes règles que les schémas zod
    du frontend : numéro obligatoire, intitulé >= 3 caractères)."""

    numero: str = Field(min_length=1)
    titre: str = Field(min_length=3)

    @field_validator("numero", "titre", mode="before")
    @classmethod
    def _strip(cls, v):
        return v.strip() if isinstance(v, str) else v


# ─── Entrées ─────────────────────────────────────────────────────────────────
class TitreIn(_Named):
    description: str = ""


class ChapitreIn(_Named):
    titre_id: int
    description: str = ""


class SectionIn(_Named):
    chapitre_id: int
    description: str = ""


class ArticleIn(_Named):
    chapitre_id: int
    section_id: Optional[int] = None
    titre: Optional[str] = Field(default=None, min_length=3)  # facultatif
    contenu: str = Field(min_length=10)

    @field_validator("titre", mode="before")
    @classmethod
    def _titre_vide_en_none(cls, v):
        # "" ou "   " envoyé par le formulaire => None (sinon min_length échoue)
        if isinstance(v, str):
            v = v.strip()
            return v or None
        return v

    @field_validator("contenu", mode="before")
    @classmethod
    def _strip_contenu(cls, v):
        return v.strip() if isinstance(v, str) else v


# ─── Sorties (même forme imbriquée que les types du frontend) ───────────────
class ArticleOut(BaseModel):
    id: int
    chapitre_id: int
    section_id: Optional[int] = None
    numero: str
    titre: Optional[str] = None
    contenu: str
    indexed: bool = False  # True si le vecteur Chroma correspond au contenu actuel
    indexed_at: Optional[datetime] = None


class SectionOut(BaseModel):
    id: int
    chapitre_id: int
    numero: str
    titre: str
    description: str = ""
    articles: List[ArticleOut] = []


class ChapitreOut(BaseModel):
    id: int
    titre_id: int
    numero: str
    titre: str
    description: str = ""
    articles: List[ArticleOut] = []  # articles directs uniquement
    sections: List[SectionOut] = []


class TitreOut(BaseModel):
    id: int
    numero: str
    titre: str
    description: str = ""
    chapitres: List[ChapitreOut] = []


class ArticleIndexResult(BaseModel):
    article_id: int
    chunk_id: str
    indexed: bool
    characters: int
    tokens_estimate: int


class ReindexScheduled(BaseModel):
    scheduled: int  # nombre d'articles à (ré)indexer en tâche de fond