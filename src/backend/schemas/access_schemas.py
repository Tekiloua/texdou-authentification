from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Role = Literal["normal", "admin", "expert"]

# "page:users", "settings:prompt", ...
CLE_PATTERN = r"^(page|settings|modeles|rag|action|api):[a-z0-9_-]+$"


class AccessItemUpdate(BaseModel):
    cle: str = Field(pattern=CLE_PATTERN, max_length=100)
    roles: list[Role]


class AccessUpdateRequest(BaseModel):
    # Uniquement les lignes modifiées (dirtyIds côté front).
    changes: list[AccessItemUpdate] = Field(min_length=1)


class AccessMatrixResponse(BaseModel):
    # { "page:users": ["admin", "expert"], ... }
    matrix: dict[str, list[Role]]