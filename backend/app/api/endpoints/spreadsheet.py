from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.services.usn_api import (
    USNAPIError,
    get_tournament as load_tournament,
    list_applications as load_applications,
    list_tournaments as load_tournaments,
)

router = APIRouter()


def _raise_api_error(exc: USNAPIError) -> None:
    status_code = (
        404 if exc.upstream_status_code == 404 else exc.status_code
    )
    raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@router.get("/spreadsheet/tournaments")
async def list_tournaments(db: Session = Depends(get_db)):
    try:
        return {"tournaments": await load_tournaments(db)}
    except USNAPIError as exc:
        _raise_api_error(exc)


@router.get("/spreadsheet/applications")
async def list_all_judge_applications(db: Session = Depends(get_db)):
    try:
        return {"applications": await load_applications(db=db)}
    except USNAPIError as exc:
        _raise_api_error(exc)


@router.get("/spreadsheet/applications/{application_id}")
async def get_any_judge_application(
    application_id: str,
    db: Session = Depends(get_db),
):
    try:
        applications = await load_applications(db=db)
    except USNAPIError as exc:
        _raise_api_error(exc)
    application = next(
        (item for item in applications if item["id"] == application_id),
        None,
    )
    if application is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена.")
    return application


@router.get("/spreadsheet/tournaments/{tournament_id}")
async def get_tournament(
    tournament_id: str,
    db: Session = Depends(get_db),
):
    try:
        return await load_tournament(tournament_id, db)
    except USNAPIError as exc:
        _raise_api_error(exc)


@router.get("/spreadsheet/tournaments/{tournament_id}/applications")
async def list_judge_applications(
    tournament_id: str,
    db: Session = Depends(get_db),
):
    try:
        tournament = await load_tournament(tournament_id, db)
    except USNAPIError as exc:
        _raise_api_error(exc)
    return {"applications": tournament["applications"]}


@router.get(
    "/spreadsheet/tournaments/{tournament_id}/applications/{application_id}"
)
async def get_judge_application(
    tournament_id: str,
    application_id: str,
    db: Session = Depends(get_db),
):
    try:
        tournament = await load_tournament(tournament_id, db)
    except USNAPIError as exc:
        _raise_api_error(exc)
    application = next(
        (
            item for item in tournament["applications"]
            if item["id"] == application_id
        ),
        None,
    )
    if application is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена.")
    return application
