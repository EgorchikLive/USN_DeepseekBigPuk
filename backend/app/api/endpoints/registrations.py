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
from app.services.usn_api import (
    USNAPIError,
    USNAPISettings,
    create_application as submit_application,
    create_participant,
    get_participant_by_email,
    get_tournament,
    list_external_applications,
    participant_to_profile,
    update_participant,
)
from app.services.validation import validate_registration

router = APIRouter()

_API_ROLE = {
    "Player": "player",
    "Voter": "voter",
    "Judge": "voter",
    "Viewer": "viewer",
    "Adviser": "adviser",
}


def _raise_api_error(exc: USNAPIError) -> None:
    status_code = (
        404 if exc.upstream_status_code == 404 else exc.status_code
    )
    raise HTTPException(status_code=status_code, detail=str(exc)) from exc


def _profile_names(full_name: str | None, participant: dict | None) -> tuple[str, str]:
    if full_name and full_name.strip():
        name_parts = full_name.strip().split()
        if len(name_parts) >= 2:
            return " ".join(name_parts[1:]), name_parts[0]
    if participant:
        return (
            str(participant.get("first_name") or ""),
            str(participant.get("last_name") or ""),
        )
    return "", ""


def _participant_payload(
    data: RegistrationCreate,
    participant: dict | None,
) -> dict:
    first_name, last_name = _profile_names(data.full_name, participant)
    payload = {
        "first_name": first_name,
        "last_name": last_name,
        "phone": data.phone or (participant or {}).get("phone") or "",
        "email": str(data.email).casefold(),
        "city": data.city or (participant or {}).get("city") or "",
        "club": (
            data.club
            or (participant or {}).get("club")
            or data.company
            or ""
        ),
        "country": data.country or (participant or {}).get("country"),
        "company": data.company or (participant or {}).get("company"),
        "position": data.position or (participant or {}).get("position"),
    }
    if (
        data.current_role == "Adviser" or data.combined
    ) and data.linked_participant_id:
        payload["seconded_player"] = data.linked_participant_id

    missing = [
        key for key in ("first_name", "last_name", "phone", "city", "club")
        if not payload[key]
    ]
    if missing:
        labels = {
            "first_name": "имя и фамилию",
            "last_name": "фамилию",
            "phone": "телефон",
            "city": "город",
            "club": "клуб или школу",
        }
        raise HTTPException(
            status_code=422,
            detail=(
                "Заполните обязательные поля профиля: "
                + ", ".join(labels[key] for key in missing)
                + "."
            ),
        )
    return payload


def _registration_response(
    application: dict,
    participant: dict,
    competition_id: str,
    role: str,
) -> RegistrationResponse:
    profile = participant_to_profile(participant)
    application_id = application.get("id")
    user_id = participant.get("id")
    if application_id is None or user_id is None:
        raise HTTPException(
            status_code=502,
            detail="Внешний API вернул заявку без ID участника или заявки.",
        )
    return RegistrationResponse(
        id=str(application_id),
        competition_id=competition_id,
        email=profile["email"],
        full_name=profile["full_name"],
        current_role=role,
        status=str(application.get("status") or "pending"),
        updated_at=application.get("created_at"),
        user_id=int(user_id),
    )


async def _create_local_registration(
    data: RegistrationCreate,
    db: Session,
) -> RegistrationResponse:
    tournament = await get_tournament(data.competition_id, db)
    validate_registration(data, tournament, db)

    if data.combined and (
        data.current_role != "Player" or not data.linked_participant_id
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Для совмещённой роли выберите роль «Игрок» и укажите "
                "игрока, которого будете сопровождать."
            ),
        )
    if data.current_role == "Adviser" and not data.linked_participant_id:
        raise HTTPException(
            status_code=422,
            detail="Укажите игрока, которого будете сопровождать.",
        )
    if (
        (data.current_role == "Adviser" or data.combined)
        and tournament["format"] != "Классика"
    ):
        raise HTTPException(
            status_code=422,
            detail="Роль «Секундант» доступна только для классического турнира.",
        )

    time_slot_ids = list(dict.fromkeys(data.time_slot_ids))
    if data.current_role in ("Voter", "Judge"):
        if not time_slot_ids:
            raise HTTPException(
                status_code=422,
                detail="Выберите хотя бы один слот доступности.",
            )
        known_slot_ids = {
            slot["time_slot_id"] for slot in tournament["schedule"]
        }
        if set(time_slot_ids) - known_slot_ids:
            raise HTTPException(
                status_code=422,
                detail="Выбраны слоты, отсутствующие в расписании турнира.",
            )

    email = str(data.email).casefold()
    registration = db.scalar(
        select(UserRegistration).where(
            UserRegistration.competition_id == data.competition_id,
            UserRegistration.email == email,
        )
    )
    if registration is None:
        registration = UserRegistration(
            competition_id=data.competition_id,
            email=email,
            status="pending",
        )
        db.add(registration)

    registration.phone = data.phone
    registration.full_name = data.full_name
    registration.company = data.company
    registration.club = data.club
    registration.position = data.position
    registration.country = data.country
    registration.city = data.city
    registration.current_role = data.current_role
    registration.linked_participant_id = data.linked_participant_id
    registration.combined = data.combined
    registration.time_slot_ids = time_slot_ids

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Заявка на этот турнир уже создана с такой почтой.",
        ) from exc
    db.refresh(registration)
    return RegistrationResponse(
        id=registration.id,
        competition_id=registration.competition_id,
        email=registration.email,
        full_name=registration.full_name,
        current_role=(
            "Player + Adviser" if registration.combined
            else registration.current_role
        ),
        status=registration.status,
        updated_at=registration.updated_at.isoformat(),
        storage_mode="local",
    )


@router.post("/check-email", response_model=EmailCheckResponse)
async def check_email(
    data: EmailCheckRequest,
    db: Session = Depends(get_db),
):
    if USNAPISettings().USN_DATA_SOURCE == "spreadsheet":
        registration = db.scalar(
            select(UserRegistration).where(
                UserRegistration.competition_id == data.competition_id,
                UserRegistration.email == str(data.email).casefold(),
            )
        )
        return EmailCheckResponse(
            exists=registration is not None,
        )

    if not data.competition_id.isdecimal():
        raise HTTPException(
            status_code=422,
            detail="Некорректный ID турнира.",
        )
    try:
        participant = await get_participant_by_email(str(data.email))
    except USNAPIError as exc:
        _raise_api_error(exc)
    return EmailCheckResponse(
        exists=participant is not None,
        registration=(
            participant_to_profile(participant)
            if participant is not None
            else None
        ),
    )


@router.post("/", response_model=RegistrationResponse)
async def create_registration(
    data: RegistrationCreate,
    db: Session = Depends(get_db),
):
    if USNAPISettings().USN_DATA_SOURCE == "spreadsheet":
        return await _create_local_registration(data, db)

    try:
        tournament = await get_tournament(data.competition_id, db)
        role = _API_ROLE[data.current_role]
        if data.combined and (
            data.current_role != "Player" or not data.linked_participant_id
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Для совмещённой роли выберите роль «Игрок» и укажите "
                    "игрока, которого будете сопровождать."
                ),
            )
        if (
            (role == "adviser" or data.combined)
            and tournament["format"] != "Классика"
        ):
            raise HTTPException(
                status_code=422,
                detail="Роль «Секундант» доступна только для классического турнира.",
            )
        if role == "adviser" and not data.linked_participant_id:
            raise HTTPException(
                status_code=422,
                detail="Укажите игрока, которого будете сопровождать.",
            )

        if role == "voter":
            if not data.time_slot_ids:
                raise HTTPException(
                    status_code=422,
                    detail="Выберите хотя бы один слот доступности.",
                )
            known_slot_ids = {
                slot["time_slot_id"] for slot in tournament["schedule"]
            }
            if set(data.time_slot_ids) - known_slot_ids:
                raise HTTPException(
                    status_code=422,
                    detail="Выбраны слоты, отсутствующие в расписании турнира.",
                )

        participant = await get_participant_by_email(str(data.email))
        profile = _participant_payload(data, participant)
        existing_applications = await list_external_applications(
            int(data.competition_id)
        )
        application_roles = [role]
        if data.combined:
            application_roles.append("adviser")
        existing_application = next((
            item for item in existing_applications
            if item.get("user_id") == (participant or {}).get("id")
            and item.get("role") in application_roles
            and item.get("status") != "rejected"
        ), None)
        if existing_application:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Для этой роли уже есть заявка. Изменить её слоты "
                    "через доступный API нельзя."
                ),
            )

        if participant is None:
            participant = await create_participant(profile)
        else:
            participant_id = participant.get("id")
            if participant_id is None:
                raise HTTPException(
                    status_code=502,
                    detail="Внешний API вернул профиль без ID участника.",
                )
            participant = await update_participant(int(participant_id), profile)

        participant_id = participant.get("id")
        if participant_id is None:
            raise HTTPException(
                status_code=502,
                detail="Внешний API вернул профиль без ID участника.",
            )
        applications = []
        for application_role in application_roles:
            application_payload = {
                "user_id": int(participant_id),
                "competition_id": int(data.competition_id),
                "role": application_role,
            }
            if application_role == "voter":
                application_payload["time_slot_ids"] = data.time_slot_ids
            applications.append(await submit_application(application_payload))
        application = applications[0]
    except USNAPIError as exc:
        _raise_api_error(exc)

    return _registration_response(
        application,
        participant,
        data.competition_id,
        "Player + Adviser" if data.combined else data.current_role,
    )
