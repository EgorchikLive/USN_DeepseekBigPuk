from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field


class RegistrationCreate(BaseModel):
    competition_id: str
    email: EmailStr
    phone: str | None = None
    full_name: str | None = None
    company: str | None = None
    club: str | None = None
    position: str | None = None
    country: str | None = None
    city: str | None = None
    experience_years: str | None = None
    current_role: str = Field(
        ...,
        pattern="^(Player|Voter|Adviser|Viewer|Judge)$",
    )
    combined: bool = False
    linked_participant_id: str | None = None
    time_slot_ids: list[int] = Field(default_factory=list)


class RegistrationResponse(BaseModel):
    id: str
    competition_id: str
    email: EmailStr
    full_name: str | None = None
    current_role: str
    status: str
    updated_at: str | None = None
    user_id: int | None = None
    storage_mode: Literal["usn_api", "local"] = "usn_api"


class EmailCheckRequest(BaseModel):
    email: EmailStr
    competition_id: str


class EmailCheckResponse(BaseModel):
    exists: bool
    registration: dict[str, Any] | None = None
