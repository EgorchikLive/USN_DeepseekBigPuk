from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.registration import UserRegistration
from app.schemas.registration import RegistrationCreate


def validate_registration(
    data: RegistrationCreate,
    competition: dict,
    registrations: Session,
):
    if (
        data.current_role == "Adviser"
        and competition["format"].casefold() != "классика"
    ):
        raise HTTPException(
            status_code=422,
            detail="Выбранная роль недоступна для этого формата"
        )

    if data.current_role == "Adviser" and not data.linked_participant_id:
        raise HTTPException(
            status_code=422,
            detail="Для роли Секундант необходимо указать игрока"
        )

    if data.linked_participant_id:
        player_found = registrations.scalar(
            select(UserRegistration.id)
            .where(
                UserRegistration.competition_id == data.competition_id,
                UserRegistration.linked_participant_id == data.linked_participant_id,
                UserRegistration.current_role == "Player",
            )
            .limit(1)
        )
        if not player_found:
            raise HTTPException(
                status_code=422,
                detail="Указанный игрок не найден в этом турнире"
            )
    return True