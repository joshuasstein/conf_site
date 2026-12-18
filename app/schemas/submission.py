import uuid
from datetime import datetime

from pydantic import BaseModel, field_validator

# The public abstract is printed in the program, so it is capped by word count.
ABSTRACT_MAX_WORDS = 300


def _check_abstract_words(value: str | None) -> str | None:
    if value is not None and len(value.split()) > ABSTRACT_MAX_WORDS:
        raise ValueError(f"Public abstract must be {ABSTRACT_MAX_WORDS} words or fewer")
    return value


class AttachmentInfo(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    file_type: str
    original_filename: str
    mime_type: str
    size_bytes: int
    uploaded_at: datetime


class CoAuthor(BaseModel):
    name: str
    email: str
    institution: str | None = None


class SubmissionCreate(BaseModel):
    title: str
    abstract_text: str
    co_authors: list[CoAuthor] = []
    keywords: list[str] = []
    track: str | None = None
    submission_type_preference: str = "either"
    # Admin-only: create the submission on behalf of this user (they become the
    # presenting author). Omitted → the caller is the presenting author.
    presenting_author_id: uuid.UUID | None = None

    _abstract_words = field_validator("abstract_text")(_check_abstract_words)


class SubmissionUpdate(BaseModel):
    title: str | None = None
    abstract_text: str | None = None
    co_authors: list[CoAuthor] | None = None
    keywords: list[str] | None = None
    track: str | None = None
    submission_type_preference: str | None = None

    _abstract_words = field_validator("abstract_text")(_check_abstract_words)


class PresenterInfo(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    full_name: str
    username: str
    email: str
    institution: str | None


class SubmissionRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    title: str
    abstract_text: str
    presenting_author_id: uuid.UUID
    presenting_author: PresenterInfo
    presenter_name_override: str | None = None
    presenter_institution_override: str | None = None
    co_authors: list[dict]
    keywords: list[str]
    track: str | None
    status: str
    submission_type_preference: str
    submitted_at: datetime | None
    updated_at: datetime
    attachments: list[AttachmentInfo] = []


class SubmissionStatusOverride(BaseModel):
    status: str
    reason: str


class SubmissionReassign(BaseModel):
    new_author_id: uuid.UUID


class PresenterEdit(BaseModel):
    """Admin/chair edit of how a submission's presenter appears in the program.

    Empty strings for the overrides clear them (fall back to the account values).
    """
    presenter_name_override: str | None = None
    presenter_institution_override: str | None = None
    co_authors: list[CoAuthor] | None = None
