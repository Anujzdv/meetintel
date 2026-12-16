import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Register(Input):
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=12, max_length=128)
    workspace: str = Field(min_length=1, max_length=120)


class Login(Input):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class WorkspaceInput(Input):
    name: str = Field(min_length=1, max_length=120)


class MemberInput(Input):
    email: str = Field(max_length=254)
    role: Literal["viewer", "editor", "admin"]


class Query(Input):
    question: str = Field(min_length=2, max_length=2000)
    meeting_ids: list[str] | None = Field(default=None, max_length=50)
    conversation_id: str | None = None
    use_model: bool = False


class Revision(Input):
    topic: str = Field(min_length=2, max_length=200)
    segment_id: str
    supersedes_id: str | None = None


class ActionUpdate(Input):
    revision: int = Field(ge=1)
    status: Literal["open", "in_progress", "done", "cancelled"]
    due_date: dt.date | None = None
    evidence_id: str | None = None


class TranscriptUpdate(Input):
    revision: int = Field(ge=1)
    text: str = Field(min_length=2, max_length=200000)


class Reindex(Input):
    revision: int = Field(ge=1)
