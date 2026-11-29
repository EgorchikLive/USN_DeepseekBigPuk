from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.registration import UserRegistration
from app.schemas.registration import (
    EmailCheckRequest,
    EmailCheckResponse,
    RegistrationCreate,
    RegistrationResponse,
)
from app.services.django_sync import sync_with_django
from app.services.spreadsheet_data import SpreadsheetDataError, get_spreadsheet_data
from app.services.validation import validate_registration

router = APIRouter()


def _find_registration(
    db: Session,
    email: str,
    competition_id: str,
) -> UserRegistration | None:
    return db.scalar(
        select(UserRegistration).where(
            UserRegistration.email == email.casefold(),
            UserRegistration.competition_id == competition_id,
        )
    )


async def _find_competition(competition_id: str) -> dict:
    try:
        spreadsheet_data = await get_spreadsheet_data()
    except SpreadsheetDataError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    competition = next(
        (
            item
            for item in spreadsheet_data["tournaments"]
            if item["id"] == competition_id
        ),
        None,
    )
    if competition is None:
        raise HTTPException(status_code=404, detail="Турнир не найден в таблице.")
    return competition


@router.post("/check-email", response_model=EmailCheckResponse)
def check_email(data: EmailCheckRequest, db: Session = Depends(get_db)):
    existing = _find_registration(db, str(data.email), data.competition_id)
    if existing:
        return EmailCheckResponse(exists=True, registration=existing.to_dict())
    return EmailCheckResponse(exists=False)


@router.post("/", response_model=RegistrationResponse)
async def create_registration(
    data: RegistrationCreate,
    db: Session = Depends(get_db),
):
    competition = await _find_competition(data.competition_id)
    validate_registration(data, competition, db)

    email = str(data.email).casefold()
    existing = _find_registration(db, email, data.competition_id)
    if existing:
        existing.full_name = data.full_name or existing.full_name
        existing.phone = data.phone or existing.phone
        existing.company = data.company or existing.company
        existing.experience_years = (
            data.experience_years or existing.experience_years
        )
        existing.current_role = data.current_role
        existing.linked_participant_id = data.linked_participant_id
        db.commit()
        db.refresh(existing)
        return existing.to_dict()

    new_registration = UserRegistration(
        competition_id=data.competition_id,
        email=email,
        phone=data.phone,
        full_name=data.full_name,
        company=data.company,
        experience_years=data.experience_years,
        current_role=data.current_role,
        linked_participant_id=data.linked_participant_id,
        status="pending",
    )
    db.add(new_registration)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Заявка на этот турнир уже создана с такой почтой.",
        ) from exc
    db.refresh(new_registration)

    await sync_with_django({
        "email": email,
        "full_name": data.full_name,
        "role": data.current_role,
        "competition_id": data.competition_id,
    })

    return new_registration.to_dict()


@router.get("/{registration_id}", response_model=RegistrationResponse)
def get_registration(
    registration_id: str,
    db: Session = Depends(get_db),
):
    registration = db.get(UserRegistration, registration_id)
    if registration is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return registration.to_dict()
