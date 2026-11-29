import re
from typing import Any


COLLEGIUMS = {
    "hiring": "Нанимающиеся на работу",
    "negotiating": "Отправляющие на переговоры",
    "trusting": "Доверяющие собственность",
}
_TIME_RANGE = re.compile(r"(\d{1,2}):(\d{2})\s*[-–—]\s*(\d{1,2}):(\d{2})")
_NEGATIVE_AVAILABILITY = re.compile(
    r"не\s+(?:участв|смогу|могу|готов)|не\s+буду|отказ",
    re.IGNORECASE,
)
_POSITIVE_AVAILABILITY = re.compile(
    r"участв|готов|могу|доступ|весь\s+день|любое\s+время",
    re.IGNORECASE,
)
_NUMERIC_DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_RUSSIAN_DATE = re.compile(
    r"\b(\d{1,2})\s+"
    r"(января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря)\s+(\d{4})\b",
    re.IGNORECASE,
)
_MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}


def staffing_requirements(tournament_format: str) -> dict[str, int]:
    if "экспресс" in str(tournament_format or "").casefold():
        return {"general": 5, "reserve": 1}
    return {**{key: 3 for key in COLLEGIUMS}, "reserve": 1}


def _minutes(value: str) -> tuple[int, int] | None:
    match = _TIME_RANGE.search(value or "")
    if not match:
        return None
    start_hour, start_minute, end_hour, end_minute = map(int, match.groups())
    if (
        start_hour > 23
        or end_hour > 23
        or start_minute > 59
        or end_minute > 59
    ):
        return None
    start = start_hour * 60 + start_minute
    end = end_hour * 60 + end_minute
    if end <= start:
        end += 24 * 60
    return start, end


def _overlaps(left: tuple[int, int] | None, right: tuple[int, int] | None) -> bool:
    return (
        left is not None
        and right is not None
        and left[0] < right[1]
        and right[0] < left[1]
    )


def _dates(value: str) -> set[str]:
    result = {
        f"{int(day):02d}.{int(month):02d}.{year}"
        for day, month, year in _NUMERIC_DATE.findall(value or "")
    }
    result.update(
        f"{int(day):02d}.{_MONTHS[month.casefold()]:02d}.{year}"
        for day, month, year in _RUSSIAN_DATE.findall(value or "")
    )
    return result


def judge_available(application: dict[str, Any], slot: dict[str, Any]) -> bool:
    slot_interval = _minutes(slot.get("time", ""))
    availability = application.get("availability") or []
    for response in availability:
        answer = str(response.get("answer") or "").strip()
        if not answer or _NEGATIVE_AVAILABILITY.search(answer):
            continue
        response_dates = _dates(str(response.get("period") or ""))
        slot_date = slot.get("date")
        if response_dates and (
            not slot_date or str(slot_date) not in response_dates
        ):
            continue
        response_intervals = list(_TIME_RANGE.finditer(answer))
        if response_intervals:
            if slot_interval and any(
                _overlaps(slot_interval, _minutes(match.group(0)))
                for match in response_intervals
            ):
                return True
            continue
        if _POSITIVE_AVAILABILITY.search(answer):
            return True
    return False


def _rating(
    ratings_by_judge: dict[str, dict[str, float]],
    judge_id: str,
    collegium: str,
) -> float | None:
    ratings = ratings_by_judge.get(judge_id) or {}
    if collegium == "general":
        values = [ratings.get(key) for key in COLLEGIUMS]
        available_values = [float(value) for value in values if value is not None]
        return (
            sum(available_values) / len(available_values)
            if available_values
            else None
        )
    value = ratings.get(collegium)
    return float(value) if value is not None else None


def _flexible(ratings: dict[str, float]) -> bool:
    values = [ratings.get(key) for key in COLLEGIUMS]
    return (
        len(values) == len(COLLEGIUMS)
        and all(value is not None for value in values)
        and len(set(values)) == 1
    )


def _phase_priority(slot: dict[str, Any]) -> int:
    is_final = re.search(
        r"финал|за\s+iii|за\s+3",
        slot.get("phase") or "",
        re.IGNORECASE,
    )
    return 0 if is_final else 1


def _candidate_order(
    application: dict[str, Any],
    collegium: str,
    ratings_by_judge: dict[str, dict[str, float]],
) -> tuple[float, int, str]:
    judge_id = str(application["judge_id"])
    ratings = ratings_by_judge.get(judge_id) or {}
    rating = _rating(ratings_by_judge, judge_id, collegium)
    # Prefer the strongest rating; on equal ratings, keep flexible judges for
    # panels where no specialist is available.
    flexible = _flexible(ratings)
    return (
        rating if rating is not None else float("inf"),
        1 if flexible else 0,
        judge_id,
    )


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().casefold())


def _has_company_conflict(
    application: dict[str, Any],
    slot: dict[str, Any],
) -> bool:
    judge_affiliations = {
        _normalize(str(application.get(key) or ""))
        for key in ("company", "club")
    } - {""}
    participant_values = (
        (slot.get("participant_companies") or [])
        + (slot.get("participants") or [])
    )
    participant_affiliations = {
        _normalize(str(value))
        for value in participant_values
        if value
    }
    return any(
        affiliation in participant
        for affiliation in judge_affiliations
        if len(affiliation) >= 4
        for participant in participant_affiliations
    )


def _slot_assignment(
    slot: dict[str, Any],
    requirements: dict[str, int],
) -> dict[str, Any]:
    panels = {
        key: {
            "title": COLLEGIUMS.get(key, "Судьи"),
            "required": count,
            "judge_ids": [],
            "shortage": count,
        }
        for key, count in requirements.items()
        if key != "reserve"
    }
    return {
        "slot_id": slot["id"],
        "time": slot.get("time", ""),
        "phase": slot.get("phase"),
        "match_count": slot.get("match_count", 0),
        "panels": panels,
        "reserve": {"judge_id": None, "required": requirements["reserve"]},
        "suggestions": {},
        "manual_baseline": {
            "judge_ids": list(slot.get("judge_ids", [])),
            "count": len(slot.get("judge_ids", [])),
        },
        "status": "needs_review",
    }


def _candidate_reason(
    application: dict[str, Any],
    panel: str,
    ratings_by_judge: dict[str, dict[str, float]],
    source: str,
) -> str:
    judge_id = str(application.get("judge_id", ""))
    rating = _rating(ratings_by_judge, judge_id, panel)
    rating_reason = (
        f"Оценка по коллегии: {rating:g}/3."
        if rating is not None
        else "Оценка по коллегии отсутствует."
    )
    if source == "reserve":
        return f"Уже выбран запасным в этом слоте; можно перевести в основную коллегию. {rating_reason}"
    if source == "neighbor":
        return f"Назначен в соседний по времени слот; доступность для этого времени указана. {rating_reason}"
    return f"Есть в базе оценок, но заявки на этот турнир нет; доступность нужно проверить. {rating_reason}"


def allocate_tournament(
    tournament: dict[str, Any],
    ratings_by_judge: dict[str, dict[str, float]],
) -> dict[str, Any]:
    requirements = staffing_requirements(tournament.get("format", ""))
    applications = tournament.get("applications") or []
    application_by_id = {
        str(application["judge_id"]): application
        for application in applications
        if application.get("judge_id")
    }
    tournament_dates = tournament.get("dates") or []
    default_date = tournament_dates[0] if len(tournament_dates) == 1 else None
    slots = [
        {**slot, "date": slot.get("date") or default_date}
        for slot in tournament.get("schedule", [])
        if slot.get("match_count", 0) > 0
    ]
    assignments = {
        slot["id"]: _slot_assignment(slot, requirements)
        for slot in slots
    }
    used_in_slot: dict[str, set[str]] = {slot["id"]: set() for slot in slots}
    occupied: list[tuple[str, tuple[int, int] | None]] = []
    ordered_slots = sorted(
        slots,
        key=lambda slot: (
            _phase_priority(slot),
            _minutes(slot.get("time", "")) or (0, 0),
            slot["id"],
        ),
    )

    def eligible(application: dict[str, Any], slot: dict[str, Any]) -> bool:
        judge_id = str(application["judge_id"])
        if (
            judge_id in used_in_slot[slot["id"]]
            or not judge_available(application, slot)
        ):
            return False
        if _has_company_conflict(application, slot):
            return False
        interval = _minutes(slot.get("time", ""))
        return not any(
            occupied_id == judge_id and _overlaps(interval, assigned_interval)
            for occupied_id, assigned_interval in occupied
        )

    for slot in ordered_slots:
        assignment = assignments[slot["id"]]
        panels = assignment["panels"]
        panel_order = list(panels)
        for panel in panel_order:
            candidates = [
                application
                for application in applications
                if eligible(application, slot)
            ]
            candidates.sort(
                key=lambda application: _candidate_order(
                    application,
                    panel,
                    ratings_by_judge,
                )
            )
            for application in candidates[:panels[panel]["required"]]:
                judge_id = str(application["judge_id"])
                panels[panel]["judge_ids"].append(judge_id)
                used_in_slot[slot["id"]].add(judge_id)
                interval = _minutes(slot.get("time", ""))
                if interval:
                    occupied.append((judge_id, interval))
            panels[panel]["shortage"] = (
                panels[panel]["required"]
                - len(panels[panel]["judge_ids"])
            )

        reserve_candidates = [
            application
            for application in applications
            if eligible(application, slot)
        ]
        reserve_candidates.sort(
            key=lambda application: _candidate_order(
                application, "general", ratings_by_judge
            )
        )
        if reserve_candidates:
            reserve_judge_id = str(reserve_candidates[0]["judge_id"])
            assignment["reserve"]["judge_id"] = reserve_judge_id
            used_in_slot[slot["id"]].add(reserve_judge_id)
            interval = _minutes(slot.get("time", ""))
            if interval:
                occupied.append((reserve_judge_id, interval))

        seat_shortage = sum(panel["shortage"] for panel in panels.values())
        reserve_missing = assignment["reserve"]["judge_id"] is None
        assignment["status"] = (
            "needs_review" if seat_shortage or reserve_missing else "proposed"
        )

    # Build targeted suggestions for missing seats using reserve, neighboring
    # slots, then rated judges who have not applied to this tournament.
    slot_positions = {slot["id"]: index for index, slot in enumerate(ordered_slots)}
    for slot in ordered_slots:
        assignment = assignments[slot["id"]]
        missing_panels = [
            panel
            for panel, details in assignment["panels"].items()
            for _ in range(details["shortage"])
        ]
        if not missing_panels and assignment["reserve"]["judge_id"] is not None:
            continue

        index = slot_positions[slot["id"]]
        neighbor_ids = set()
        neighbors = (
            ordered_slots[max(0, index - 1):index]
            + ordered_slots[index + 1:index + 2]
        )
        for nearby in neighbors:
            neighbor_ids.update(
                judge_id
                for panel in assignments[nearby["id"]]["panels"].values()
                for judge_id in panel["judge_ids"]
            )
            reserve_id = assignments[nearby["id"]]["reserve"]["judge_id"]
            if reserve_id:
                neighbor_ids.add(reserve_id)

        panels_to_fill = missing_panels or ["reserve"]
        for panel in panels_to_fill:
            options = []
            own_reserve = assignment["reserve"]["judge_id"]
            if own_reserve and panel != "reserve":
                application = application_by_id.get(own_reserve)
                if application and not _has_company_conflict(application, slot):
                    options.append((0, application, "reserve"))

            for judge_id in neighbor_ids:
                if judge_id in used_in_slot[slot["id"]] or judge_id == own_reserve:
                    continue
                application = application_by_id.get(judge_id)
                if (
                    application
                    and judge_available(application, slot)
                    and not _has_company_conflict(application, slot)
                    and not any(
                        occupied_id == judge_id
                        and _overlaps(
                            _minutes(slot.get("time", "")),
                            occupied_interval,
                        )
                        for occupied_id, occupied_interval in occupied
                    )
                ):
                    options.append((1, application, "neighbor"))

            for judge_id in ratings_by_judge:
                if (
                    judge_id in application_by_id
                    or judge_id in used_in_slot[slot["id"]]
                    or judge_id in slot.get("judge_ids", [])
                ):
                    continue
                application = {"judge_id": judge_id}
                options.append((2, application, "database"))

            options.sort(key=lambda option: (
                option[0],
                *_candidate_order(
                    option[1],
                        panel if panel != "reserve" else "general",
                        ratings_by_judge,
                ),
            ))
            assignment["suggestions"][panel] = [
                {
                    "judge_id": str(application["judge_id"]),
                    "source": source,
                    "rating": _rating(
                        ratings_by_judge,
                        str(application["judge_id"]),
                        panel if panel != "reserve" else "general",
                    ),
                    "reason": _candidate_reason(
                        application,
                        panel if panel != "reserve" else "general",
                        ratings_by_judge,
                        source,
                    ),
                }
                for _, application, source in options[:5]
            ]

    for assignment in assignments.values():
        proposed_ids = [
            judge_id
            for panel in assignment["panels"].values()
            for judge_id in panel["judge_ids"]
        ]
        if assignment["reserve"]["judge_id"]:
            proposed_ids.append(assignment["reserve"]["judge_id"])
        manual_ids = assignment["manual_baseline"]["judge_ids"]
        assignment["comparison"] = {
            "retained_judge_ids": [
                judge_id for judge_id in proposed_ids if judge_id in manual_ids
            ],
            "proposed_only_judge_ids": [
                judge_id for judge_id in proposed_ids if judge_id not in manual_ids
            ],
            "manual_only_judge_ids": [
                judge_id for judge_id in manual_ids if judge_id not in proposed_ids
            ],
        }

    return {
        "tournament_id": tournament["id"],
        "tournament_format": tournament.get("format"),
        "requirements": requirements,
        "slots": list(assignments.values()),
        "summary": {
            "game_slot_count": len(slots),
            "problem_slot_count": sum(
                assignment["status"] == "needs_review"
                for assignment in assignments.values()
            ),
            "allocated_judge_count": sum(
                len(panel["judge_ids"])
                for assignment in assignments.values()
                for panel in assignment["panels"].values()
            ) + sum(bool(assignment["reserve"]["judge_id"]) for assignment in assignments.values()),
        },
    }
