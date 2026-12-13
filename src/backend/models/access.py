from sqlalchemy import Boolean, Column, Integer, String, UniqueConstraint
from src.backend.db.database import Base


class Access(Base):
    """Une ligne = « le rôle X a (ou non) accès à la fonctionnalité Y ».

    `cle` suit la convention du front : "page:users", "settings:prompt"...
    """

    __tablename__ = "access"
    __table_args__ = (UniqueConstraint("cle", "role", name="uq_access_cle_role"),)

    id = Column(Integer, primary_key=True, index=True)
    cle = Column(String(100), nullable=False, index=True)
    role = Column(String(20), nullable=False)  # normal | admin | expert
    autorise = Column(Boolean, nullable=False, default=False)