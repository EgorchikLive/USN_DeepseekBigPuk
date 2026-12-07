import asyncio
from datetime import date
from pathlib import Path
import re
from typing import Any, Literal
from urllib.parse import quote

import httpx
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.registration import UserRegistration
from app.services.spreadsheet_data import (
    SpreadsheetDataError,
    get_spreadsheet_data,
)


class USNAPISettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        case_sensitive=False,
        extra="ignore",
    )

    USN_DATA_SOURCE: Literal["usn_api", "spreadsheet"] = "usn_api"
    USN_API_BASE_URL: str = "https://devcompetition.usnexpert.com/api"
    USN_API_USERNAME: str | None = None
    USN_API_PASSWORD: str | None = None
    USN_API_TIMEOUT_SECONDS: float = Field(default=20, gt=0, le=120)


class USNAPIError(Exception):
    def __init__(
        self,
        message: str,
        status_code: int = 502,
        upstream_status_code: int | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.upstream_status_code = upstream_status_code


async def _load_spreadsheet_data() -> dict[str, Any]:
    try:
        return await get_spreadsheet_data()
    except SpreadsheetDataError as exc:
        raise USNAPIError(str(exc), status_code=502) from exc


async def get_judge_ratings() -> dict[str, dict[str, float]]:
    if USNAPISettings().USN_DATA_SOURCE != "spreadsheet":
        return {}
    data = await _load_spreadsheet_data()
    return data.get("ratings_by_judge") or {}


def _normalize_spreadsheet_tournament(
    tournament: dict[str, Any],
    db: Session | None = None,
) -> dict[str, Any]:
    schedule = [
        {
            **slot,
            "time_slot_id": int(slot.get("time_slot_id") or index),
            "match_count": int(
                slot.get("match_count")
                if slot.get("match_count") is not None
                else len(slot.get("match_numbers") or [])
            ),
        }
        for index, slot in enumerate(tournament.get("schedule") or [], start=1)
    ]
    normalized = {
        **tournament,
        "schedule": schedule,
        "is_past": _is_past(tournament.get("dates")),
    }
    if db is not None:
        normalized["applications"] = [
            *(tournament.get("applications") or []),
            *_local_applications(normalized, db),
        ]
    return normalized


def _local_applications(
    tournament: dict[str, Any],
    db: Session,
) -> list[dict[str, Any]]:
    registrations = db.scalars(
        select(UserRegistration).where(
            UserRegistration.competition_id == tournament["id"],
            UserRegistration.current_role.in_(("Voter", "Judge")),
            UserRegistration.status != "rejected",
        )
    ).all()
    slots_by_id = {
        slot["time_slot_id"]: slot
        for slot in tournament.get("schedule", [])
    }
    applications = []
    for registration in registrations:
        availability = [
            {
                "period": slots_by_id[slot_id].get("date") or "",
                "answer": slots_by_id[slot_id].get("time") or "",
            }
            for slot_id in registration.time_slot_ids or []
            if slot_id in slots_by_id
        ]
        applications.append({
            "id": registration.id,
            "application_id": registration.id,
            "user_id": f"LOCAL_{registration.id}",
            "judge_id": f"LOCAL_{registration.id}",
            "name": registration.full_name or "",
            "telegram": "",
            "role": "voter",
            "status": registration.status,
            "city": registration.city or "",
            "club": registration.club or "",
            "introduction": "",
            "availability": availability,
            "tournament_id": tournament["id"],
            "tournament_title": tournament["title"],
            "tournament_format": tournament["format"],
            "tournament_date": tournament.get("date"),
            "tournament_dates": tournament.get("dates") or [],
        })
    return applications


class USNAPI:
    def __init__(
        self,
        settings: USNAPISettings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.settings = settings or USNAPISettings()
        self.transport = transport

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        username = self.settings.USN_API_USERNAME
        password = self.settings.USN_API_PASSWORD
        if not username or not password:
            raise USNAPIError(
                "Не настроены USN_API_USERNAME и USN_API_PASSWORD.",
                status_code=503,
            )

        url = f"{self.settings.USN_API_BASE_URL.rstrip('/')}/{path.lstrip('/')}"
        try:
            async with httpx.AsyncClient(
                auth=(username, password),
                timeout=self.settings.USN_API_TIMEOUT_SECONDS,
                transport=self.transport,
            ) as client:
                response = await client.request(
                    method,
                    url,
                    params=params,
                    json=json,
                )
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise USNAPIError(
                f"Внешний API вернул HTTP {exc.response.status_code}.",
                status_code=502,
                upstream_status_code=exc.response.status_code,
            ) from exc
        except httpx.RequestError as exc:
            raise USNAPIError(
                "Не удалось связаться с внешним API.",
                status_code=502,
            ) from exc

        try:
            return response.json()
        except ValueError as exc:
            raise USNAPIError(
                "Внешний API вернул ответ в неподдерживаемом формате.",
                status_code=502,
            ) from exc


def _items(payload: Any, resource: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict) and isinstance(payload.get("results"), list):
        items = payload["results"]
    else:
        raise USNAPIError(
            f"Внешний API вернул неверный формат списка {resource}.",
            status_code=502,
        )
    if not all(isinstance(item, dict) for item in items):
        raise USNAPIError(
            f"Внешний API вернул неверный формат списка {resource}.",
            status_code=502,
        )
    return items


def _format_label(value: Any) -> str:
    return {
        "classic": "Классика",
        "quick": "Экспресс",
        "team": "Командный",
    }.get(str(value or "").casefold(), "Формат не указан")


def _date_label(value: Any) -> str | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return None


def _is_past(dates: list[str] | None) -> bool:
    parsed_dates = []
    for value in dates or []:
        try:
            if "." in value:
                day, month, year = map(int, value.split("."))
                parsed_dates.append(date(year, month, day))
            else:
                parsed_dates.append(date.fromisoformat(value[:10]))
        except (AttributeError, TypeError, ValueError):
            continue
    return bool(parsed_dates) and max(parsed_dates) < date.today()


def _time_label(value: Any) -> str:
    if not value:
        return ""
    text = str(value)
    match = re.match(r"^(\d{1,2}:\d{2})", text)
    return match.group(1) if match else text


def _minutes(value: str) -> tuple[int, int] | None:
    match = re.search(r"(\d{1,2}):(\d{2})", value or "")
    if not match:
        return None
    hour, minute = map(int, match.groups())
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute, hour * 60 + minute


def _interval(value: dict[str, Any]) -> tuple[int, int] | None:
    start = _minutes(_time_label(value.get("start_time")))
    end = _minutes(_time_label(value.get("end_time")))
    if not start or not end:
        return None
    start_minute = start[0]
    end_minute = end[0]
    if end_minute <= start_minute:
        end_minute += 24 * 60
    return start_minute, end_minute


def _overlaps(
    left: tuple[int, int] | None,
    right: tuple[int, int] | None,
) -> bool:
    return (
        left is not None
        and right is not None
        and left[0] < right[1]
        and right[0] < left[1]
    )


def _application_slot_ids(application: dict[str, Any]) -> set[str]:
    slot_ids = application.get("time_slot_ids") or []
    if application.get("time_slot_id") is not None:
        slot_ids = [*slot_ids, application["time_slot_id"]]
    return {str(slot_id) for slot_id in slot_ids if slot_id is not None}


def _normalize_application(
    application: dict[str, Any],
    slots: list[dict[str, Any]],
    tournament: dict[str, Any],
) -> dict[str, Any]:
    user_id = application.get("user_id")
    application_id = application.get("id")
    if user_id is None or application_id is None:
        raise USNAPIError(
            "В заявке внешнего API отсутствует ID участника или заявки.",
            status_code=502,
        )

    selected_slot_ids = _application_slot_ids(application)
    profile = application.get("profile")
    if not isinstance(profile, dict):
        profile = application.get("user")
    if not isinstance(profile, dict):
        profile = {}
    profile_name = (
        application.get("full_name")
        or profile.get("full_name")
        or " ".join(
            str(profile.get(field) or "").strip()
            for field in ("last_name", "first_name", "middle_name")
        ).strip()
    )
    telegram = (
        application.get("telegram")
        or profile.get("telegram")
        or profile.get("telegram_username")
        or ""
    )
    availability = [
        {
            "period": slot.get("date") or "",
            "answer": slot.get("time") or "",
        }
        for slot in slots
        if slot["id"] in selected_slot_ids
    ]
    return {
        "id": str(application_id),
        "application_id": int(application_id),
        "user_id": int(user_id),
        "judge_id": str(user_id),
        "role": application.get("role"),
        "status": application.get("status"),
        "name": str(profile_name or ""),
        "telegram": str(telegram),
        "city": "",
        "club": "",
        "introduction": "",
        "availability": availability,
        "tournament_id": tournament["id"],
        "tournament_title": tournament["title"],
        "tournament_format": tournament["format"],
        "tournament_date": tournament["date"],
        "tournament_dates": tournament["dates"],
    }


def _normalize_tournament(
    competition: dict[str, Any],
    games: list[dict[str, Any]],
    raw_slots: list[dict[str, Any]],
    raw_applications: list[dict[str, Any]],
) -> dict[str, Any]:
    competition_id = competition.get("id")
    if competition_id is None:
        raise USNAPIError("В турнире внешнего API отсутствует ID.", status_code=502)

    start_date = _date_label(
        competition.get("start_date") or competition.get("date_start")
    )
    end_date = _date_label(
        competition.get("end_date") or competition.get("date_end")
    )
    dates = list(dict.fromkeys(value for value in (start_date, end_date) if value))
    title = str(competition.get("name") or f"Турнир {competition_id}")
    tournament = {
        "id": str(competition_id),
        "title": title,
        "source_sheet": "API USN",
        "format": _format_label(competition.get("competition_type")),
        "year": int(dates[0][-4:]) if dates else None,
        "date": dates[0] if dates else None,
        "dates": dates,
        "is_past": _is_past(dates),
        "problematic_slots": None,
    }

    active_slots = [
        slot for slot in raw_slots
        if slot.get("id") is not None and slot.get("is_active", True) is not False
    ]
    schedule = []
    for raw_slot in active_slots:
        slot_day = _date_label(raw_slot.get("slot_day"))
        start_time = _time_label(raw_slot.get("start_time"))
        end_time = _time_label(raw_slot.get("end_time"))
        slot_interval = _interval(raw_slot)
        slot_date = slot_day or (dates[0] if len(dates) == 1 else None)
        matching_games = []
        for game in games:
            game_date = _date_label(game.get("start_time"))
            if slot_date and game_date and slot_date != game_date:
                continue
            game_interval = _interval(game)
            if _overlaps(slot_interval, game_interval):
                matching_games.append(game)
        schedule.append({
            "id": str(raw_slot["id"]),
            "time_slot_id": int(raw_slot["id"]),
            "date": slot_date,
            "time": f"{start_time}–{end_time}".strip("–"),
            "phase": slot_date,
            "match_count": len(matching_games),
            "match_ids": [
                int(game["id"]) for game in matching_games
                if game.get("id") is not None
            ],
            "judge_ids": [],
            "assigned_judge_count": 0,
            "participants": [],
        })

    tournament["schedule"] = schedule
    tournament["applications"] = [
        _normalize_application(application, schedule, tournament)
        for application in raw_applications
        if application.get("role") == "voter"
        and application.get("status") != "rejected"
    ]
    return tournament


async def list_tournaments(
    db: Session | None = None,
) -> list[dict[str, Any]]:
    if USNAPISettings().USN_DATA_SOURCE == "spreadsheet":
        data = await _load_spreadsheet_data()
        result = []
        for item in data["tournaments"]:
            tournament = _normalize_spreadsheet_tournament(item, db)
            result.append({
                "id": tournament["id"],
                "title": tournament["title"],
                "source_sheet": tournament["source_sheet"],
                "format": tournament["format"],
                "year": tournament["year"],
                "date": tournament["date"],
                "dates": tournament["dates"],
                "is_past": tournament["is_past"],
                "problematic_slots": tournament["problematic_slots"],
                "schedule_slot_count": len(tournament["schedule"]),
                "judge_application_count": len(tournament["applications"]),
            })
        return result

    api = USNAPI()
    competitions = _items(
        await api.request(
            "GET",
            "/competitions/",
            params={"page_size": 100},
        ),
        "турниров",
    )
    semaphore = asyncio.Semaphore(5)

    async def counts(competition: dict[str, Any]) -> tuple[int, int]:
        competition_id = competition.get("id")
        if competition_id is None:
            raise USNAPIError("В турнире внешнего API отсутствует ID.", 502)
        async with semaphore:
            slots, applications = await asyncio.gather(
                api.request(
                    "GET",
                    "/time-slots/",
                    params={"competition_id": competition_id},
                ),
                api.request(
                    "GET",
                    "/applications/list/",
                    params={"competition_id": competition_id},
                ),
            )
        return (
            len(_items(slots, "слотов")),
            len([
                item for item in _items(applications, "заявок")
                if item.get("role") == "voter"
                and item.get("status") != "rejected"
            ]),
        )

    counts_by_competition = await asyncio.gather(
        *(counts(item) for item in competitions)
    )
    result = []
    for competition, (slot_count, application_count) in zip(
        competitions,
        counts_by_competition,
    ):
        start_date = _date_label(
            competition.get("start_date") or competition.get("date_start")
        )
        end_date = _date_label(
            competition.get("end_date") or competition.get("date_end")
        )
        dates = list(dict.fromkeys(
            value for value in (start_date, end_date) if value
        ))
        result.append({
            "id": str(competition["id"]),
            "title": str(competition.get("name") or f"Турнир {competition['id']}"),
            "source_sheet": "API USN",
            "format": _format_label(competition.get("competition_type")),
            "year": int(dates[0][-4:]) if dates else None,
            "date": dates[0] if dates else None,
            "dates": dates,
            "is_past": _is_past(dates),
            "problematic_slots": None,
            "schedule_slot_count": slot_count,
            "judge_application_count": application_count,
        })
    return result


async def get_tournament(
    tournament_id: str,
    db: Session | None = None,
) -> dict[str, Any]:
    if USNAPISettings().USN_DATA_SOURCE == "spreadsheet":
        data = await _load_spreadsheet_data()
        tournament = next(
            (
                item for item in data["tournaments"]
                if item["id"] == tournament_id
            ),
            None,
        )
        if tournament is None:
            raise USNAPIError(
                "Турнир не найден в локальном источнике.",
                status_code=404,
                upstream_status_code=404,
            )
        normalized = _normalize_spreadsheet_tournament(tournament, db)
        normalized["judge_clubs"] = data.get("judge_clubs") or {}
        return normalized

    try:
        external_id = int(tournament_id)
    except ValueError as exc:
        raise USNAPIError("Некорректный ID турнира.", 404) from exc

    api = USNAPI()
    competition, games, slots, applications = await asyncio.gather(
        api.request("GET", f"/competitions/{external_id}/"),
        api.request("GET", f"/competitions/{external_id}/games/"),
        api.request(
            "GET",
            "/time-slots/",
            params={"competition_id": external_id},
        ),
        api.request(
            "GET",
            "/applications/list/",
            params={"competition_id": external_id},
        ),
    )
    return _normalize_tournament(
        competition,
        _items(games, "игр"),
        _items(slots, "слотов"),
        _items(applications, "заявок"),
    )


async def list_applications(
    tournament_id: str | None = None,
    db: Session | None = None,
) -> list[dict[str, Any]]:
    if USNAPISettings().USN_DATA_SOURCE == "spreadsheet":
        data = await _load_spreadsheet_data()
        if tournament_id is not None:
            tournament = await get_tournament(tournament_id, db)
            return tournament["applications"]

        applications = [
            application
            for tournament in data["tournaments"]
            for application in tournament.get("applications") or []
        ]
        if db is not None:
            for item in data["tournaments"]:
                normalized = _normalize_spreadsheet_tournament(item, db)
                applications.extend(
                    application
                    for application in normalized["applications"]
                    if str(application.get("judge_id", "")).startswith("LOCAL_")
                )
        return applications

    if tournament_id is not None:
        tournament = await get_tournament(tournament_id, db)
        return tournament["applications"]

    api = USNAPI()
    applications = _items(
        await api.request("GET", "/applications/list/"),
        "заявок",
    )
    return [
        {
            **application,
            "id": str(application["id"]),
            "application_id": int(application["id"]),
            "user_id": int(application["user_id"]),
            "judge_id": str(application["user_id"]),
            "availability": [],
        }
        for application in applications
        if application.get("role") == "voter"
        and application.get("status") != "rejected"
        and application.get("id") is not None
        and application.get("user_id") is not None
    ]


async def get_participant_by_email(email: str) -> dict[str, Any] | None:
    api = USNAPI()
    encoded_email = quote(email, safe="")
    try:
        result = await api.request(
            "GET",
            f"/users/by-email/{encoded_email}/",
        )
    except USNAPIError as exc:
        if exc.upstream_status_code == 404:
            return None
        raise
    if not isinstance(result, dict):
        raise USNAPIError("Внешний API вернул неверный профиль участника.")
    return result


async def create_participant(data: dict[str, Any]) -> dict[str, Any]:
    result = await USNAPI().request("POST", "/users/", json=data)
    if not isinstance(result, dict):
        raise USNAPIError("Внешний API вернул неверный профиль участника.")
    return result


async def update_participant(
    participant_id: int,
    data: dict[str, Any],
) -> dict[str, Any]:
    result = await USNAPI().request(
        "PUT",
        f"/users/{participant_id}/",
        json=data,
    )
    if not isinstance(result, dict):
        raise USNAPIError("Внешний API вернул неверный профиль участника.")
    return result


async def create_application(data: dict[str, Any]) -> dict[str, Any]:
    result = await USNAPI().request("POST", "/applications/", json=data)
    if not isinstance(result, dict):
        raise USNAPIError("Внешний API вернул неверную заявку.")
    return result


async def list_external_applications(competition_id: int) -> list[dict[str, Any]]:
    result = await USNAPI().request(
        "GET",
        "/applications/list/",
        params={"competition_id": competition_id},
    )
    return _items(result, "заявок")


def participant_to_profile(participant: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": participant.get("id"),
        "email": participant.get("email"),
        "phone": participant.get("phone"),
        "full_name": " ".join(
            value for value in (
                participant.get("last_name"),
                participant.get("first_name"),
            )
            if value
        ),
        "company": participant.get("company"),
        "club": participant.get("club"),
        "position": participant.get("position"),
        "country": participant.get("country"),
        "city": participant.get("city"),
    }
