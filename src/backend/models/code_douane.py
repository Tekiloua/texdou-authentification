"""
code_douane.py
──────────────
Modèles SQLAlchemy du Code : Titre > Chapitre > [Section] > Article.

Un article = un chunk dans Chroma (id "article:{id}"). Pour savoir si le
vecteur est à jour, on stocke sur l'article :
  - index_hash  : hash du texte réellement embeddé (hiérarchie + contenu),
                  donc il change aussi quand l'intitulé d'un titre/chapitre
                  parent change ;
  - indexed_at  : date de la dernière indexation réussie.
Un article est "à jour" quand index_hash == hash recalculé à la volée.
"""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from src.backend.db.database import Base


class TitreDouane(Base):
    __tablename__ = "code_douane_titres"

    id = Column(Integer, primary_key=True, index=True)
    numero = Column(String, nullable=False)  # "PREMIER", "II", "IV BIS"... (non triable)
    titre = Column(String, nullable=False)
    description = Column(Text, nullable=False, default="")

    chapitres = relationship(
        "ChapitreDouane",
        back_populates="titre_parent",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ChapitreDouane.id",
    )


class ChapitreDouane(Base):
    __tablename__ = "code_douane_chapitres"

    id = Column(Integer, primary_key=True, index=True)
    titre_id = Column(
        Integer,
        ForeignKey("code_douane_titres.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    numero = Column(String, nullable=False)
    titre = Column(String, nullable=False)  # intitulé du chapitre
    description = Column(Text, nullable=False, default="")

    titre_parent = relationship("TitreDouane", back_populates="chapitres")
    sections = relationship(
        "SectionDouane", back_populates="chapitre_parent",
        cascade="all, delete-orphan", passive_deletes=True,
        order_by="SectionDouane.id",
    )
    articles = relationship(
        "ArticleDouane",
        back_populates="chapitre_parent",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ArticleDouane.id",
    )


class SectionDouane(Base):
    __tablename__ = "code_douane_sections"

    id = Column(Integer, primary_key=True, index=True)
    chapitre_id = Column(Integer, ForeignKey("code_douane_chapitres.id", ondelete="CASCADE"), nullable=False, index=True)
    numero = Column(String, nullable=False)
    titre = Column(String, nullable=False)
    description = Column(Text, nullable=False, default="")

    chapitre_parent = relationship("ChapitreDouane", back_populates="sections")
    # Une section supprimée est vide d'articles après leur détachement explicite dans la route.
    articles = relationship("ArticleDouane", back_populates="section_parent", order_by="ArticleDouane.id")


class ArticleDouane(Base):
    __tablename__ = "code_douane_articles"

    id = Column(Integer, primary_key=True, index=True)
    chapitre_id = Column(
        Integer,
        ForeignKey("code_douane_chapitres.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    section_id = Column(Integer, ForeignKey("code_douane_sections.id", ondelete="SET NULL"), nullable=True, index=True)
    numero = Column(String, nullable=False)
    titre = Column(String, nullable=True)  # intitulé de l'article (facultatif)
    contenu = Column(Text, nullable=False)

    # Suivi de l'indexation Chroma
    index_hash = Column(String, nullable=True)
    indexed_at = Column(DateTime, nullable=True)

    chapitre_parent = relationship("ChapitreDouane", back_populates="articles")
    section_parent = relationship("SectionDouane", back_populates="articles")