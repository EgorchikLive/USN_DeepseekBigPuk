import asyncio
import re
import time
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

import httpx
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class SpreadsheetSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        case_sensitive=False,
        extra="ignore",
    )

    USN_SPREADSHEET_ID: str = ""
    USN_EXTRA_SPREADSHEET_IDS: str = ""
    SPREADSHEET_CACHE_TTL_SECONDS: int = Field(default=300, gt=0, le=3600)
    SPREADSHEET_TIMEOUT_SECONDS: float = Field(default=30, gt=0, le=120)


class SpreadsheetDataError(Exception):
    pass


_TIME_RANGE = re.compile(r"(\d{1,2}:\d{2})\s*[-–—]\s*(\d{1,2}:\d{2})")
_JUDGE_ID = re.compile(r"\bJUDGE_[A-Z0-9_-]+\b", re.IGNORECASE)
_COLLEGIUM_KEYS = ("hiring", "negotiating", "trusting")
_PLAYER_ID = re.compile(r"\bPLAYER_[A-Z0-9_-]+\b", re.IGNORECASE)
_NUMERIC_DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_RUSSIAN_DATE = re.compile(
    r"\b(\d{1,2})\s+"
    r"(января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря)\s+(\d{4})\b",
    re.IGNORECASE,
)
_MONTHS = {
    "января": "01",
    "февраля": "02",
    "марта": "03",
    "апреля": "04",
    "мая": "05",
    "июня": "06",
    "июля": "07",
    "августа": "08",
    "сентября": "09",
    "октября": "10",
    "ноября": "11",
    "декабря": "12",
}

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_cache_lock = asyncio.Lock()


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _date_labels(value: str) -> list[str]:
    dates = [
        f"{int(day):02d}.{int(month):02d}.{year}"
        for day, month, year in _NUMERIC_DATE.findall(value)
    ]
    dates.extend(
        f"{int(day):02d}.{_MONTHS[month.casefold()]}.{year}"
        for day, month, year in _RUSSIAN_DATE.findall(value)
    )
    return list(dict.fromkeys(dates))


def _tournament_kind(name: str) -> str | None:
    normalized = name.casefold()
    if "стратегии" in normalized:
        return "strategy"
    if "сотруднич" in normalized:
        return "cooperation"
    if "вызова" in normalized and "экспр" in normalized:
        return "challenge-express"
    if "вызова" in normalized and "класс" in normalized:
        return "challenge-classic"
    return None


def _format_label(name: str) -> str:
    normalized = name.casefold()
    if "команд" in normalized or "коман" in normalized:
        return "Командный"
    if "экспресс" in normalized:
        return "Экспресс"
    if "классик" in normalized:
        return "Классика"
    return "Формат не указан"


def _find_header_row(worksheet) -> tuple[int, list[str]] | None:
    for row_number, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
        if _text(row[0] if row else "").casefold() == "время":
            return row_number, [_text(value) for value in row]
    return None


def _judge_ids_in_row(row: tuple[Any, ...]) -> list[str]:
    ids = []
    for value in row[6:]:
        ids.extend(match.group(0).upper() for match in _JUDGE_ID.finditer(_text(value)))
    return ids


def _match_number(value: Any) -> str | None:
    text = _text(value)
    if re.fullmatch(r"\d+(?:\.0+)?", text):
        return str(int(float(text)))
    return None


def _parse_schedule(worksheet, tournament_id: str) -> list[dict[str, Any]]:
    header = _find_header_row(worksheet)
    if header is None:
        return []

    header_row, _ = header
    schedule: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    current_date: str | None = None

    for row_number, row in enumerate(
        worksheet.iter_rows(values_only=True),
        start=1,
    ):
        first_cell = _text(row[0] if row else "")
        day_date = _day_header_date(first_cell)
        if day_date:
            current_date = day_date
        if row_number <= header_row:
            continue

        if first_cell.casefold() == "время":
            current = None
            continue

        time_match = _TIME_RANGE.search(first_cell)
        if time_match:
            trailing_text = first_cell[time_match.end():].strip(" \t\r\n-/–—")
            phase = trailing_text or None
            current = {
                "id": f"{tournament_id}-slot-{len(schedule) + 1}",
                "time": f"{time_match.group(1)}–{time_match.group(2)}",
                "phase": phase,
                "date": current_date,
                "judge_ids": [],
                "match_numbers": [],
                "participants": [],
                "assigned_judge_count": 0,
            }
            schedule.append(current)
        elif current is None and _judge_ids_in_row(row):
            current = {
                "id": f"{tournament_id}-slot-{len(schedule) + 1}",
                "time": "Время не указано",
                "phase": None,
                "date": current_date,
                "judge_ids": [],
                "match_numbers": [],
                "participants": [],
                "assigned_judge_count": 0,
            }
            schedule.append(current)

        if current is None:
            continue

        match_number = _match_number(row[1] if len(row) > 1 else None)
        if match_number and match_number not in current["match_numbers"]:
            current["match_numbers"].append(match_number)

        participant = _text(row[2] if len(row) > 2 else None)
        if participant and participant not in current["participants"]:
            current["participants"].append(participant)

        for judge_id in _judge_ids_in_row(row):
            if judge_id not in current["judge_ids"]:
                current["judge_ids"].append(judge_id)
        current["assigned_judge_count"] = len(current["judge_ids"])

    for slot in schedule:
        slot["match_count"] = len(slot["match_numbers"])
    return schedule


def _problematic_slots(worksheet) -> str | None:
    rows = list(worksheet.iter_rows(values_only=True))
    for row_index, row in enumerate(rows):
        for column_index, value in enumerate(row):
            label = _text(value)
            if "проблемные слоты" not in label.casefold():
                continue

            note = label.split(":", 1)[1].strip() if ":" in label else ""
            if note:
                return note

            for candidate in row[column_index + 1:]:
                note = _text(candidate)
                if note:
                    return note

            if row_index + 1 < len(rows):
                next_row = rows[row_index + 1]
                for candidate in next_row[column_index:]:
                    note = _text(candidate)
                    if note:
                        return note
    return None


def _parse_applications(worksheet, tournament_id: str) -> list[dict[str, Any]]:
    rows = worksheet.iter_rows(values_only=True)
    headers = next(rows, ())
    header_text = [_text(value).casefold() for value in headers]

    def find_column(fragment: str) -> int | None:
        return next(
            (index for index, value in enumerate(header_text) if fragment in value),
            None,
        )

    city_column = find_column("город")
    club_column = find_column("клуб")
    introduction_column = find_column("как вас представить")
    name_column = find_column("фио")
    if name_column is None:
        name_column = find_column("фамилия имя")
    telegram_column = find_column("telegram")
    if telegram_column is None:
        telegram_column = find_column("телеграм")
    availability_columns = [
        index
        for index, value in enumerate(header_text)
        if "прошу зарегистрировать" in value
    ]
    availability_periods = _availability_periods(headers, availability_columns)
    applications = []

    for row_number, row in enumerate(rows, start=2):
        judge_id = next(
            (
                match.group(0).upper()
                for value in row
                for match in _JUDGE_ID.finditer(_text(value))
            ),
            None,
        )
        if not judge_id:
            continue

        availability = []
        for column_index, period in zip(
            availability_columns,
            availability_periods,
        ):
            answer = _text(row[column_index] if column_index < len(row) else None)
            if answer:
                availability.append({
                    "period": period,
                    "answer": answer,
                })

        applications.append({
            "id": f"{tournament_id}-{row_number}-{judge_id}",
            "judge_id": judge_id,
            "name": (
                _text(row[name_column])
                if name_column is not None
                and name_column < len(row)
                and not _JUDGE_ID.fullmatch(_text(row[name_column]))
                else ""
            ),
            "telegram": (
                _text(row[telegram_column])
                if telegram_column is not None and telegram_column < len(row)
                else ""
            ),
            "city": _text(row[city_column]) if city_column is not None and city_column < len(row) else "",
            "club": _text(row[club_column]) if club_column is not None and club_column < len(row) else "",
            "introduction": (
                _text(row[introduction_column])
                if introduction_column is not None and introduction_column < len(row)
                else ""
            ),
            "availability": availability,
        })
    return applications


def _day_header_date(value: str) -> str | None:
    for pattern in (_NUMERIC_DATE, _RUSSIAN_DATE):
        match = pattern.match(value)
        if match:
            return _date_labels(match.group(0))[0]
    return None


def _availability_periods(
    headers: tuple[Any, ...],
    availability_columns: list[int],
) -> list[str]:
    periods = []
    previous_date: date | None = None
    seen_dates: set[date] = set()
    for column_index in availability_columns:
        header = _text(headers[column_index])
        parsed_dates = _date_labels(header)
        if not parsed_dates:
            periods.append(header)
            continue

        day, month, year = map(int, parsed_dates[0].split("."))
        parsed = date(year, month, day)
        if parsed in seen_dates and previous_date is not None:
            parsed = previous_date + timedelta(days=1)
        periods.append(parsed.strftime("%d.%m.%Y"))
        seen_dates.add(parsed)
        previous_date = parsed
    return periods


def _application_dates(worksheet) -> list[str]:
    headers = next(worksheet.iter_rows(values_only=True), ())
    availability_columns = [
        index
        for index, header in enumerate(headers)
        if "прошу зарегистрировать" in _text(header).casefold()
    ]
    return list(dict.fromkeys(
        period
        for period in _availability_periods(headers, availability_columns)
        if _date_labels(period)
    ))


def _parse_player_companies(workbook) -> dict[str, str]:
    player_companies = {}
    for worksheet in workbook.worksheets:
        if not worksheet.title.casefold().startswith("участники"):
            continue
        rows = list(worksheet.iter_rows(values_only=True))
        header_index = next(
            (
                index
                for index, row in enumerate(rows)
                if any(
                    _text(value).casefold() == "id игрока"
                    for value in row
                )
                and any(
                    "клуб" in _text(value).casefold()
                    and ("школ" in _text(value).casefold()
                         or "/" in _text(value))
                    for value in row
                )
            ),
            None,
        )
        if header_index is None:
            continue

        headers = [_text(value).casefold() for value in rows[header_index]]
        id_column = headers.index("id игрока")
        company_column = next(
            index
            for index, value in enumerate(headers)
            if "клуб" in value and ("школ" in value or "/" in value)
        )
        for row in rows[header_index + 1:]:
            player_id = _text(
                row[id_column] if id_column < len(row) else ""
            ).upper()
            company = _text(
                row[company_column] if company_column < len(row) else ""
            )
            if _PLAYER_ID.fullmatch(player_id) and company:
                player_companies[player_id] = company
    return player_companies


def _parse_ratings(workbook) -> list[dict[str, Any]]:
    summaries = []
    for worksheet in workbook.worksheets:
        if not worksheet.title.casefold().startswith("оценки"):
            continue

        rows = worksheet.iter_rows(values_only=True)
        headers = next(rows, ())
        scores_by_criterion: list[list[int]] = [
            [] for _ in range(max(len(headers) - 1, 0))
        ]
        rated_judges = set()

        for row in rows:
            judge_id = _text(row[0] if row else "")
            if not judge_id:
                continue
            rated_judges.add(judge_id)
            for index in range(1, min(len(row), len(headers))):
                try:
                    score = int(row[index])
                except (TypeError, ValueError):
                    continue
                if score in (1, 2, 3):
                    scores_by_criterion[index - 1].append(score)

        criteria = []
        for index, scores in enumerate(scores_by_criterion, start=1):
            if not scores:
                continue
            criteria.append({
                "name": _text(headers[index]),
                "response_count": len(scores),
                "average": round(sum(scores) / len(scores), 2),
                "scores": {str(score): scores.count(score) for score in (1, 2, 3)},
            })

        summaries.append({
            "sheet": worksheet.title,
            "rated_judge_count": len(rated_judges),
            "criteria": criteria,
        })
    return summaries


def _parse_judge_ratings(workbook) -> dict[str, dict[str, float]]:
    scores: dict[str, dict[str, list[int]]] = {}
    rating_keys = (*_COLLEGIUM_KEYS, "hard_negotiating")
    for worksheet in workbook.worksheets:
        if not worksheet.title.casefold().startswith("оценки"):
            continue
        rows = worksheet.iter_rows(values_only=True)
        headers = next(rows, ())
        criterion_keys = []
        for header in headers[1:]:
            normalized = _text(header).casefold()
            if "жестк" in normalized and "переговор" in normalized:
                criterion_keys.append("hard_negotiating")
            elif "нанимающ" in normalized:
                criterion_keys.append("hiring")
            elif "отправляющ" in normalized and "переговор" in normalized:
                criterion_keys.append("negotiating")
            elif "доверяющ" in normalized or "собственност" in normalized:
                criterion_keys.append("trusting")
            else:
                criterion_keys.append(None)

        for row in rows:
            judge_id = _text(row[0] if row else "").upper()
            if not _JUDGE_ID.fullmatch(judge_id):
                continue
            judge_scores = scores.setdefault(
                judge_id,
                {key: [] for key in rating_keys},
            )
            for index, key in enumerate(criterion_keys, start=1):
                if key is None or index >= len(row):
                    continue
                try:
                    rating = int(row[index])
                except (TypeError, ValueError):
                    continue
                if rating in (1, 2, 3):
                    judge_scores[key].append(rating)

    return {
        judge_id: {
            key: round(sum(values) / len(values), 2)
            for key, values in ratings.items()
            if values
        }
        for judge_id, ratings in scores.items()
    }


def parse_workbook(content: bytes) -> dict[str, Any]:
    try:
        workbook = load_workbook(
            BytesIO(content),
            read_only=True,
            data_only=True,
        )
    except (BadZipFile, InvalidFileException) as exc:
        raise SpreadsheetDataError("Google Sheets вернул файл неизвестного формата.") from exc

    try:
        response_sheets = [
            worksheet
            for worksheet in workbook.worksheets
            if worksheet.title.casefold().startswith("ответы")
        ]
        if not response_sheets:
            raise SpreadsheetDataError("В таблице не найдены листы ответов судей.")
        response_by_kind_year = {}
        for response_sheet in response_sheets:
            kind = _tournament_kind(response_sheet.title)
            if not kind:
                continue
            title_year = re.search(r"\b20\d{2}\b", response_sheet.title)
            years = (
                {int(title_year.group(0))}
                if title_year
                else {
                    int(period[-4:])
                    for period in _application_dates(response_sheet)
                }
            )
            for response_year in years:
                response_by_kind_year.setdefault(
                    (kind, response_year),
                    response_sheet,
                )

        tournaments = []
        player_companies = _parse_player_companies(workbook)
        for worksheet in workbook.worksheets:
            if worksheet.title.casefold().startswith(("ответы", "оценки")):
                continue
            if _find_header_row(worksheet) is None:
                continue

            title = _text(worksheet["A1"].value) or worksheet.title
            tournament_id = f"tournament-{len(tournaments) + 1:02d}"
            metadata = _text(worksheet["A4"].value)
            dates = _date_labels(metadata)
            year_match = re.search(r"\b20\d{2}\b", worksheet.title)
            year = int(year_match.group(0)) if year_match else (
                int(dates[0][-4:]) if dates else None
            )

            application_sheet = None
            kind = _tournament_kind(worksheet.title)
            if year is not None and kind:
                application_sheet = response_by_kind_year.get((kind, year))
            applications = (
                _parse_applications(application_sheet, tournament_id)
                if application_sheet
                else []
            )
            if application_sheet:
                dates.extend(_application_dates(application_sheet))
            for application in applications:
                for availability in application["availability"]:
                    dates.extend(_date_labels(availability["period"]))
            dates = list(dict.fromkeys(dates))
            schedule = _parse_schedule(worksheet, tournament_id)
            for slot in schedule:
                companies = []
                seen_companies = set()
                for participant in slot["participants"]:
                    for match in _PLAYER_ID.finditer(participant):
                        company = player_companies.get(match.group(0).upper())
                        if company and company not in seen_companies:
                            seen_companies.add(company)
                            companies.append(company)
                slot["participant_companies"] = companies
            if len(dates) == 1:
                for slot in schedule:
                    slot["date"] = slot.get("date") or dates[0]

            tournaments.append({
                "id": tournament_id,
                "title": title,
                "source_sheet": worksheet.title,
                "format": _format_label(worksheet.title),
                "year": year,
                "date": dates[0] if dates else None,
                "dates": dates,
                "problematic_slots": _problematic_slots(worksheet),
                "schedule": schedule,
                "applications": applications,
            })

        if not tournaments:
            raise SpreadsheetDataError("В таблице не найдены листы с расписанием турниров.")

        ratings = _parse_ratings(workbook)
        if len(ratings) < 2:
            raise SpreadsheetDataError(
                "В таблице не найдены обе вкладки оценок судей."
            )
        return {
            "tournaments": tournaments,
            "ratings_summary": ratings,
            "ratings_by_judge": _parse_judge_ratings(workbook),
        }
    finally:
        workbook.close()


async def get_spreadsheet_data(
    settings: SpreadsheetSettings | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    config = settings or SpreadsheetSettings()
    sources = _spreadsheet_sources(config)
    loaded = [
        (
            prefix,
            await _load_spreadsheet(
                spreadsheet_id,
                config,
                force_refresh,
            ),
        )
        for spreadsheet_id, prefix in sources
    ]
    return _merge_spreadsheet_data(loaded)


def _spreadsheet_sources(
    settings: SpreadsheetSettings,
) -> list[tuple[str, str]]:
    primary_id = settings.USN_SPREADSHEET_ID.strip()
    if not primary_id:
        raise SpreadsheetDataError(
            "Задайте USN_SPREADSHEET_ID в backend/.env."
        )

    sources = [(primary_id, "")]
    seen = {primary_id}
    extra_number = 0
    for spreadsheet_id in settings.USN_EXTRA_SPREADSHEET_IDS.split(","):
        spreadsheet_id = spreadsheet_id.strip()
        if not spreadsheet_id or spreadsheet_id in seen:
            continue
        seen.add(spreadsheet_id)
        extra_number += 1
        sources.append((spreadsheet_id, f"extra{extra_number}-"))
    return sources


async def _load_spreadsheet(
    spreadsheet_id: str,
    settings: SpreadsheetSettings,
    force_refresh: bool,
) -> dict[str, Any]:
    now = time.monotonic()
    cached = _cache.get(spreadsheet_id)
    if (
        not force_refresh
        and cached is not None
        and now - cached[0] < settings.SPREADSHEET_CACHE_TTL_SECONDS
    ):
        return cached[1]

    async with _cache_lock:
        now = time.monotonic()
        cached = _cache.get(spreadsheet_id)
        if (
            not force_refresh
            and cached is not None
            and now - cached[0] < settings.SPREADSHEET_CACHE_TTL_SECONDS
        ):
            return cached[1]

        export_url = (
            "https://docs.google.com/spreadsheets/d/"
            f"{spreadsheet_id}/export?format=xlsx"
        )
        try:
            async with httpx.AsyncClient(
                timeout=settings.SPREADSHEET_TIMEOUT_SECONDS,
                follow_redirects=True,
            ) as client:
                response = await client.get(export_url)
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise SpreadsheetDataError(
                f"Экспорт Google Sheets вернул HTTP {exc.response.status_code}."
            ) from exc
        except httpx.RequestError as exc:
            raise SpreadsheetDataError(
                "Не удалось загрузить таблицу Google Sheets."
            ) from exc

        data = await asyncio.to_thread(
            parse_workbook,
            response.content,
        )
        _cache[spreadsheet_id] = (time.monotonic(), data)
        return data


def _merge_spreadsheet_data(
    loaded: list[tuple[str, dict[str, Any]]],
) -> dict[str, Any]:
    tournaments = []
    ratings_summary = []
    rating_values: dict[str, dict[str, list[float]]] = {}
    judge_clubs: dict[str, tuple[int, str]] = {}
    for prefix, data in loaded:
        source_tournaments = [
            _prefix_tournament(tournament, prefix)
            for tournament in data["tournaments"]
        ]
        tournaments.extend(source_tournaments)
        for tournament in source_tournaments:
            year = int(tournament.get("year") or 0)
            for application in tournament.get("applications") or []:
                judge_id = _text(application.get("judge_id")).upper()
                club = _text(application.get("club"))
                if not judge_id or not club:
                    continue
                previous = judge_clubs.get(judge_id)
                if previous is None or year >= previous[0]:
                    judge_clubs[judge_id] = (year, club)
        label = f"{prefix.rstrip('-')}: " if prefix else ""
        ratings_summary.extend(
            {**summary, "sheet": f"{label}{summary['sheet']}"}
            for summary in data["ratings_summary"]
        )
        for judge_id, ratings in data["ratings_by_judge"].items():
            judge_ratings = rating_values.setdefault(judge_id, {})
            for criterion, rating in ratings.items():
                judge_ratings.setdefault(criterion, []).append(rating)

    ratings_by_judge = {
        judge_id: {
            criterion: round(sum(values) / len(values), 2)
            for criterion, values in ratings.items()
        }
        for judge_id, ratings in rating_values.items()
    }
    return {
        "tournaments": tournaments,
        "ratings_summary": ratings_summary,
        "ratings_by_judge": ratings_by_judge,
        "judge_clubs": {
            judge_id: club
            for judge_id, (_, club) in judge_clubs.items()
        },
    }


def _prefix_tournament(
    tournament: dict[str, Any],
    prefix: str,
) -> dict[str, Any]:
    if not prefix:
        return tournament
    tournament_id = f"{prefix}{tournament['id']}"
    return {
        **tournament,
        "id": tournament_id,
        "schedule": [
            {**slot, "id": f"{prefix}{slot['id']}"}
            for slot in tournament["schedule"]
        ],
        "applications": [
            {
                **application,
                "id": f"{prefix}{application['id']}",
                "tournament_id": tournament_id,
            }
            for application in tournament["applications"]
        ],
    }
