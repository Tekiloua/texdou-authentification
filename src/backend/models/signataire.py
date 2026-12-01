from sqlalchemy import Column, Integer, String, ForeignKey
from src.backend.db.database import Base

class Signataire(Base):
    __tablename__ = "signataires"
    id = Column(Integer, primary_key=True)
    texte_id = Column(Integer, ForeignKey("textes.id", ondelete="CASCADE"), nullable=False, index=True)
    nom = Column(String, nullable=True)
    titre = Column(String, nullable=True)
    ordre = Column(Integer, nullable=False)
