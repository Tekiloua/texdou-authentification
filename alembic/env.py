from logging.config import fileConfig

from src.backend.db.database import Base

from src.backend.models.categorie import Categorie
from src.backend.models.consommation import Consommation
from src.backend.models.conversation import Conversation
from src.backend.models.document import Document
from src.backend.models.historique import Historique
from src.backend.models.lien_utile import Liens_Utile
from src.backend.models.message import Message
from src.backend.models.statut import Statut
from src.backend.models.texte_document import Texte_Document
from src.backend.models.texte_reference import Texte_Reference
from src.backend.models.texte_theme import Texte_Theme
from src.backend.models.texte import Texte
from src.backend.models.theme import Theme
from src.backend.models.user import User
from src.backend.models.signataire import Signataire
from src.backend.models.code_douane import TitreDouane, ChapitreDouane, SectionDouane, ArticleDouane
from src.backend.models.access import Access
from src.backend.models.modele import Modele, RagIndexState, RagReindexJob

from src.backend.models.prompt import Prompt, PromptVersion

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context


config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


target_metadata = Base.metadata


def run_migrations_offline() -> None:

    url = config.get_main_option("sqlalchemy.url")

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:

    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:

        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()