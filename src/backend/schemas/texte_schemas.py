from datetime import date
from typing import Optional, List

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

class SignataireInput(BaseModel):
    nom: Optional[str] = None
    titre: Optional[str] = None

    @model_validator(mode="after")
    def validate_identity(self):
        self.nom = (self.nom or "").strip() or None
        self.titre = (self.titre or "").strip() or None
        if not self.nom or self.nom.lower() == "vide":
            raise ValueError("Le nom du signataire est obligatoire")
        return self

class SignataireResponse(BaseModel):
    nom: Optional[str] = None
    titre: Optional[str] = None
    ordre: int
    model_config = ConfigDict(from_attributes=True)

class TexteCreate(BaseModel):
    # wp_id: Optional[int] = 0
    titre: str
    numero: Optional[str] = None
    date_mise_en_vigueur: Optional[date] = None
    signataires: List[SignataireInput] = Field(min_length=1)
    resume: Optional[str] = None
    mots_cles: Optional[str] = None
    contenu_html: Optional[str] = None
    categorie_id: int
    statut_id: int
    # note_presentation_id: Optional[int] = None
    publish: Optional[int] = 0
    theme_ids: Optional[List[int]] = []  # pour lier les thèmes en même temps

class TexteUpdate(BaseModel):
    # Tous les champs sont optionnels : seuls ceux fournis seront modifiés
    # (mise à jour partielle, cf. `exclude_unset` côté route).
    titre: Optional[str] = None
    numero: Optional[str] = None
    date_mise_en_vigueur: Optional[date] = None
    signataires: Optional[List[SignataireInput]] = Field(default=None, min_length=1)

    @field_validator("signataires")
    @classmethod
    def reject_null(cls, value):
        if value is None:
            raise ValueError("Au moins un signataire est requis")
        return value
    resume: Optional[str] = None
    mots_cles: Optional[str] = None
    contenu_html: Optional[str] = None
    categorie_id: Optional[int] = None
    statut_id: Optional[int] = None
    publish: Optional[int] = None
    theme_ids: Optional[List[int]] = None  # None = ne pas toucher aux thèmes


class DeleteTextesPayload(BaseModel):
    ids: List[int]
    delete_vector_copy: bool = False


class TexteResponse(BaseModel):
    id: int
    # wp_id: Optional[int] = None
    titre: str
    numero: Optional[str] = None
    date_mise_en_vigueur: Optional[date] = None
    signataires: List[SignataireResponse] = Field(default_factory=list)
    resume: Optional[str] = None
    mots_cles: Optional[str] = None
    contenu_html: Optional[str] = None
    categorie: Optional[str] = None
    statut: Optional[str] = None
    categorie_id: Optional[int] = None
    statut_id: Optional[int] = None
    # note_presentation_id: Optional[int] = None
    publish: int
    themes: List[str] = []
    model_config = ConfigDict(from_attributes=True)