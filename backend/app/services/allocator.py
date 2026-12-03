import re
from collections import Counter
from typing import Any


_TIME_RANGE = re.compile(r"(\d{1,2}):(\d{2})\s*[-–—]\s*(\d{1,2}):(\d{2})")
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
    primary = 5 if "экспресс" in str(tournament_format or "").casefold() else 9
    return {"general": primary, "reserve": 1}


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
    slot_date = slot.get("date")
    for response in application.get("availability") or []:
        response_dates = _dates(str(response.get("period") or ""))
        if response_dates and (
            not slot_date or str(slot_date) not in response_dates
        ):
            continue
        response_interval = _minutes(str(response.get("answer") or ""))
        if _overlaps(slot_interval, response_interval):
            return True
    return False


def _candidate_order(application: dict[str, Any]) -> tuple[int, int | str]:
    user_id = str(application["judge_id"])
    return (0, int(user_id)) if user_id.isdigit() else (1, user_id)


def _phase_priority(slot: dict[str, Any]) -> int:
    is_final = re.search(
        r"финал|за\s+iii|за\s+3",
        slot.get("phase") or "",
        re.IGNORECASE,
    )
    return 0 if is_final else 1


def _slot_assignment(
    slot: dict[str, Any],
    requirements: dict[str, int],
) -> dict[str, Any]:
    required = requirements["general"]
    return {
        "slot_id": slot["id"],
        "time": slot.get("time", ""),
        "phase": slot.get("phase"),
        "match_count": slot.get("match_count", 0),
        "panels": {
            "general": {
                "title": "Судьи",
                "required": required,
                "judge_ids": [],
                "shortage": required,
            },
        },
        "available_candidate_count": 0,
        "reserve": {"judge_id": None, "required": requirements["reserve"]},
        "suggestions": {},
        "manual_baseline": {
            "judge_ids": list(slot.get("judge_ids", [])),
            "count": len(slot.get("judge_ids", [])),
        },
        "status": "needs_review",
    }


def allocate_tournament(tournament: dict[str, Any]) -> dict[str, Any]:
    requirements = staffing_requirements(tournament.get("format", ""))
    applications = tournament.get("applications") or []
    application_by_id = {
        str(application["judge_id"]): application
        for application in applications
        if application.get("judge_id")
    }
    dates = tournament.get("dates") or []
    default_date = dates[0] if len(dates) == 1 else None
    slots = [
        {**slot, "date": slot.get("date") or default_date}
        for slot in tournament.get("schedule", [])
        if slot.get("match_count", 0) > 0
    ]
    assignments = {
        slot["id"]: _slot_assignment(slot, requirements)
        for slot in slots
    }
    available_slot_counts = {
        str(application["judge_id"]): sum(
            judge_available(application, slot) for slot in slots
        )
        for application in applications
        if application.get("judge_id")
    }
    assignment_counts: Counter[str] = Counter()
    used_in_slot: dict[str, set[str]] = {
        slot["id"]: set() for slot in slots
    }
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
        user_id = str(application["judge_id"])
        if (
            user_id in used_in_slot[slot["id"]]
            or not judge_available(application, slot)
        ):
            return False
        interval = _minutes(slot.get("time", ""))
        return not any(
            occupied_id == user_id and _overlaps(interval, assigned_interval)
            for occupied_id, assigned_interval in occupied
        )

    def candidate_priority(application: dict[str, Any]) -> tuple:
        user_id = str(application["judge_id"])
        available_slots = available_slot_counts[user_id]
        assigned_slots = assignment_counts[user_id]
        return (
            assigned_slots / max(available_slots, 1),
            assigned_slots,
            available_slots,
            *_candidate_order(application),
        )

    for slot in ordered_slots:
        assignment = assignments[slot["id"]]
        assignment["available_candidate_count"] = sum(
            judge_available(application, slot)
            for application in applications
        )
        candidates = sorted(
            (application for application in applications if eligible(application, slot)),
            key=candidate_priority,
        )
        panel = assignment["panels"]["general"]
        for application in candidates[:panel["required"]]:
            user_id = str(application["judge_id"])
            panel["judge_ids"].append(user_id)
            used_in_slot[slot["id"]].add(user_id)
            assignment_counts[user_id] += 1
            interval = _minutes(slot.get("time", ""))
            if interval:
                occupied.append((user_id, interval))
        panel["shortage"] = panel["required"] - len(panel["judge_ids"])

        reserve_candidates = sorted(
            (application for application in applications if eligible(application, slot)),
            key=candidate_priority,
        )
        if reserve_candidates:
            reserve_id = str(reserve_candidates[0]["judge_id"])
            assignment["reserve"]["judge_id"] = reserve_id
            used_in_slot[slot["id"]].add(reserve_id)
            assignment_counts[reserve_id] += 1
            interval = _minutes(slot.get("time", ""))
            if interval:
                occupied.append((reserve_id, interval))

        assignment["status"] = (
            "needs_review"
            if panel["shortage"] or assignment["reserve"]["judge_id"] is None
            else "proposed"
        )

    slot_positions = {slot["id"]: index for index, slot in enumerate(ordered_slots)}
    for slot in ordered_slots:
        assignment = assignments[slot["id"]]
        missing_seats = assignment["panels"]["general"]["shortage"]
        reserve_missing = assignment["reserve"]["judge_id"] is None
        if not missing_seats and not reserve_missing:
            continue

        index = slot_positions[slot["id"]]
        neighbors = (
            ordered_slots[max(0, index - 1):index]
            + ordered_slots[index + 1:index + 2]
        )
        neighbor_ids = set()
        for nearby in neighbors:
            nearby_assignment = assignments[nearby["id"]]
            neighbor_ids.update(
                nearby_assignment["panels"]["general"]["judge_ids"]
            )
            if nearby_assignment["reserve"]["judge_id"]:
                neighbor_ids.add(nearby_assignment["reserve"]["judge_id"])

        options = []
        own_reserve = assignment["reserve"]["judge_id"]
        if own_reserve and missing_seats:
            options.append({
                "judge_id": own_reserve,
                "source": "reserve",
                "reason": "Уже назначен запасным в этом слоте.",
            })
        for user_id in neighbor_ids:
            if user_id in used_in_slot[slot["id"]] or user_id == own_reserve:
                continue
            application = application_by_id.get(user_id)
            if (
                application
                and judge_available(application, slot)
                and not any(
                    occupied_id == user_id
                    and _overlaps(
                        _minutes(slot.get("time", "")),
                        occupied_interval,
                    )
                    for occupied_id, occupied_interval in occupied
                )
            ):
                options.append({
                    "judge_id": user_id,
                    "source": "neighbor",
                    "reason": "Доступен по заявке и назначен в соседний слот.",
                })

        options.sort(key=lambda option: _candidate_order({
            "judge_id": option["judge_id"],
        }))
        if missing_seats:
            assignment["suggestions"]["general"] = options[:5]
        if reserve_missing:
            assignment["suggestions"]["reserve"] = options[:5]

    for assignment in assignments.values():
        proposed_ids = list(assignment["panels"]["general"]["judge_ids"])
        reserve_id = assignment["reserve"]["judge_id"]
        if reserve_id:
            proposed_ids.append(reserve_id)
        manual_ids = assignment["manual_baseline"]["judge_ids"]
        assignment["comparison"] = {
            "retained_judge_ids": [
                user_id for user_id in proposed_ids if user_id in manual_ids
            ],
            "proposed_only_judge_ids": [
                user_id for user_id in proposed_ids if user_id not in manual_ids
            ],
            "manual_only_judge_ids": [
                user_id for user_id in manual_ids if user_id not in proposed_ids
            ],
        }

    relative_loads = [
        assignment_counts[user_id] / available_slots
        for user_id, available_slots in available_slot_counts.items()
        if available_slots
    ]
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
                len(assignment["panels"]["general"]["judge_ids"])
                + bool(assignment["reserve"]["judge_id"])
                for assignment in assignments.values()
            ),
        },
        "workload_summary": {
            "available_candidate_count": len(relative_loads),
            "assigned_candidate_count": len(assignment_counts),
            "min_assignments": min(assignment_counts.values(), default=0),
            "max_assignments": max(assignment_counts.values(), default=0),
            "min_relative_load": round(min(relative_loads), 2)
            if relative_loads else 0,
            "max_relative_load": round(max(relative_loads), 2)
            if relative_loads else 0,
        },
    }


def recommend_invitation_candidates(
    tournament: dict[str, Any],
    allocation: dict[str, Any],
    ratings_by_judge: dict[str, dict[str, float]],
    selected_slot_id: str | None = None,
    limit: int = 3,
) -> dict[str, Any]:
    allocation_slots = allocation.get("slots", [])
    if selected_slot_id:
        allocation_slots = [
            slot for slot in allocation_slots
            if slot["slot_id"] == selected_slot_id
        ]

    needed_count = sum(
        max(slot["panels"]["general"].get("shortage", 0), 0)
        + (slot["reserve"].get("judge_id") is None)
        for slot in allocation_slots
    )

    already_in_tournament = {
        str(application.get("judge_id"))
        for application in tournament.get("applications", [])
        if application.get("judge_id")
    }
    already_in_tournament.update(
        str(judge_id)
        for slot in tournament.get("schedule", [])
        for judge_id in slot.get("judge_ids", [])
    )

    candidates = []
    for raw_judge_id, raw_ratings in ratings_by_judge.items():
        judge_id = str(raw_judge_id).strip().upper()
        if not judge_id or judge_id in already_in_tournament:
            continue

        ratings = {
            str(criterion): round(float(score), 2)
            for criterion, score in raw_ratings.items()
            if isinstance(score, (int, float))
            and not isinstance(score, bool)
            and 1 <= score <= 3
        }
        if not ratings:
            continue

        average_rating = round(sum(ratings.values()) / len(ratings), 2)
        candidates.append({
            "judge_id": judge_id,
            "average_rating": average_rating,
            "rated_criteria_count": len(ratings),
            "ratings": ratings,
            "availability_confirmed": False,
            "conflict_status": "unknown",
            "employment_status": "unknown",
        })

    candidates.sort(
        key=lambda candidate: (
            -candidate["average_rating"],
            -candidate["rated_criteria_count"],
            candidate["judge_id"],
        )
    )
    recommendations = candidates[:limit] if needed_count else []

    return {
        "needed_count": needed_count,
        "candidate_pool_size": len(candidates),
        "candidates": recommendations,
        "more_candidates_available": len(candidates) > len(recommendations),
        "limit": limit,
    }
