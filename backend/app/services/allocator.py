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
    if "экспресс" in str(tournament_format or "").casefold():
        return {"general": 5, "reserve": 1}
    return {
        "hiring": 3,
        "negotiating": 3,
        "trusting": 3,
        "reserve": 1,
    }


def _minutes(value: str) -> list[tuple[int, int]]:
    intervals = []
    for match in _TIME_RANGE.finditer(value or ""):
        start_hour, start_minute, end_hour, end_minute = map(
            int,
            match.groups(),
        )
        if (
            start_hour > 23
            or end_hour > 23
            or start_minute > 59
            or end_minute > 59
        ):
            continue
        start = start_hour * 60 + start_minute
        end = end_hour * 60 + end_minute
        if end <= start:
            end += 24 * 60
        intervals.append((start, end))
    return intervals


def _slot_minutes(value: str) -> tuple[int, int] | None:
    intervals = _minutes(value)
    return intervals[0] if intervals else None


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
    slot_interval = _slot_minutes(slot.get("time", ""))
    if slot_interval is None:
        return False
    slot_start = slot_interval[0]
    slot_date = slot.get("date")
    for response in application.get("availability") or []:
        response_dates = _dates(str(response.get("period") or ""))
        if response_dates and (
            not slot_date or str(slot_date) not in response_dates
        ):
            continue
        answer = str(response.get("answer") or "")
        if re.search(r"\bне\s+участв", answer, re.IGNORECASE):
            continue
        if any(
            start <= slot_start <= end
            for start, end in _minutes(answer)
        ):
            return True
    return False


def _candidate_order(application: dict[str, Any]) -> tuple[int, int | str]:
    user_id = str(application["judge_id"])
    return (0, int(user_id)) if user_id.isdigit() else (1, user_id)


def _normalized_club(value: Any) -> str:
    normalized = " ".join(str(value or "").casefold().split())
    return "" if normalized == "самостоятельно" else normalized


def _has_club_conflict(
    application: dict[str, Any],
    slot: dict[str, Any],
) -> bool:
    judge_club = _normalized_club(application.get("club"))
    if not judge_club:
        return False
    player_clubs = {
        _normalized_club(company)
        for company in slot.get("participant_companies") or []
    }
    player_clubs.discard("")
    return judge_club in player_clubs


def _judge_rating(
    judge_id: str,
    panel: str,
    ratings_by_judge: dict[str, dict[str, float]],
) -> tuple[float, bool]:
    ratings = ratings_by_judge.get(judge_id.upper(), {})
    criterion = "hard_negotiating" if panel == "general" else panel
    score = ratings.get(criterion)
    if score is None:
        return 0.0, False
    return float(score), True


def _reserve_rating(
    judge_id: str,
    ratings_by_judge: dict[str, dict[str, float]],
) -> tuple[float, bool]:
    ratings = ratings_by_judge.get(judge_id.upper(), {})
    values = [
        float(ratings[criterion])
        for criterion in ("hiring", "negotiating", "trusting")
        if ratings.get(criterion) is not None
    ]
    return (sum(values) / len(values), True) if values else (0.0, False)


def _phase_priority(slot: dict[str, Any]) -> int:
    phase = (slot.get("phase") or "").casefold()
    if re.search(r"\b(?:поединок\s+)?за\s+(?:iii|3)\s+место\b", phase):
        return 1
    if re.search(r"(?<![а-я])финал(?![а-я])", phase):
        return 0
    if "полуфинал" in phase or re.search(r"\b1\s*/\s*2\s+финал", phase):
        return 2
    if "четвертьфинал" in phase or re.search(r"\b1\s*/\s*4\s+финал", phase):
        return 3
    if re.search(r"\b1\s*/\s*8\s+финал", phase):
        return 4
    return 5


def _slot_assignment(
    slot: dict[str, Any],
    requirements: dict[str, int],
) -> dict[str, Any]:
    panel_titles = {
        "general": "Коллегия экспресса",
        "hiring": "Нанимающиеся на работу",
        "negotiating": "Отправляющие на переговоры",
        "trusting": "Доверяющие собственность",
    }
    panels = {
        panel: {
            "title": panel_titles[panel],
            "required": required,
            "judge_ids": [],
            "shortage": required,
        }
        for panel, required in requirements.items()
        if panel != "reserve"
    }
    return {
        "slot_id": slot["id"],
        "date": slot.get("date"),
        "time": slot.get("time", ""),
        "phase": slot.get("phase"),
        "match_count": slot.get("match_count", 0),
        "panels": panels,
        "available_candidate_count": 0,
        "reserve": {"judge_id": None, "required": requirements["reserve"]},
        "suggestions": {},
        "excluded_by_conflict": [],
        "unrated_judge_ids": [],
        "manual_baseline": {
            "judge_ids": list(slot.get("judge_ids", [])),
            "count": len(slot.get("judge_ids", [])),
        },
        "status": "needs_review",
    }


def allocate_tournament(
    tournament: dict[str, Any],
    ratings_by_judge: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    requirements = staffing_requirements(tournament.get("format", ""))
    panel_requirements = {
        panel: required
        for panel, required in requirements.items()
        if panel != "reserve"
    }
    ratings_by_judge = ratings_by_judge or {}
    applications = tournament.get("applications") or []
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
            judge_available(application, slot)
            and not _has_club_conflict(application, slot)
            for slot in slots
        )
        for application in applications
        if application.get("judge_id")
    }
    assignment_counts: Counter[str] = Counter()
    used_in_slot: dict[str, set[str]] = {
        slot["id"]: set() for slot in slots
    }
    occupied: list[tuple[str, str | None, tuple[int, int]]] = []
    ordered_slots = sorted(
        slots,
        key=lambda slot: (
            _phase_priority(slot),
            slot.get("date") or "",
            (_slot_minutes(slot.get("time", "")) or (0, 0))[0],
            slot["id"],
        ),
    )

    def eligible(application: dict[str, Any], slot: dict[str, Any]) -> bool:
        user_id = str(application["judge_id"])
        if (
            user_id in used_in_slot[slot["id"]]
            or not judge_available(application, slot)
            or _has_club_conflict(application, slot)
        ):
            return False
        interval = _slot_minutes(slot.get("time", ""))
        return not any(
            occupied_id == user_id
            and occupied_date == slot.get("date")
            and _overlaps(interval, assigned_interval)
            for occupied_id, occupied_date, assigned_interval in occupied
        )

    def candidate_priority(
        application: dict[str, Any],
        panel: str,
    ) -> tuple:
        user_id = str(application["judge_id"])
        score, _ = _judge_rating(user_id, panel, ratings_by_judge)
        return (
            -score,
            assignment_counts[user_id],
            *_candidate_order(application),
        )

    for slot in ordered_slots:
        assignment = assignments[slot["id"]]
        assignment["available_candidate_count"] = sum(
            judge_available(application, slot)
            and not _has_club_conflict(application, slot)
            for application in applications
        )
        assignment["excluded_by_conflict"] = sorted(
            {
                str(application["judge_id"])
                for application in applications
                if application.get("judge_id")
                and _has_club_conflict(application, slot)
            },
            key=lambda user_id: _candidate_order({"judge_id": user_id}),
        )

        for seat_index in range(max(panel_requirements.values(), default=0)):
            for panel, required in panel_requirements.items():
                if seat_index >= required:
                    continue
                candidates = sorted(
                    (
                        application
                        for application in applications
                        if eligible(application, slot)
                    ),
                    key=lambda application: candidate_priority(
                        application,
                        panel,
                    ),
                )
                if not candidates:
                    continue

                application = candidates[0]
                user_id = str(application["judge_id"])
                assignment["panels"][panel]["judge_ids"].append(user_id)
                used_in_slot[slot["id"]].add(user_id)
                assignment_counts[user_id] += 1
                _, rated = _judge_rating(user_id, panel, ratings_by_judge)
                if not rated and user_id not in assignment["unrated_judge_ids"]:
                    assignment["unrated_judge_ids"].append(user_id)
                interval = _slot_minutes(slot.get("time", ""))
                if interval:
                    occupied.append((user_id, slot.get("date"), interval))

        for panel, required in panel_requirements.items():
            panel_result = assignment["panels"][panel]
            panel_result["shortage"] = required - len(panel_result["judge_ids"])

        reserve_candidates = sorted(
            (
                application
                for application in applications
                if eligible(application, slot)
            ),
            key=lambda application: (
                -_reserve_rating(
                    str(application["judge_id"]),
                    ratings_by_judge,
                )[0],
                assignment_counts[str(application["judge_id"])],
                *_candidate_order(application),
            ),
        )
        if reserve_candidates:
            reserve_candidate = reserve_candidates[0]
            reserve_id = str(reserve_candidate["judge_id"])
            assignment["reserve"]["judge_id"] = reserve_id
            used_in_slot[slot["id"]].add(reserve_id)
            assignment_counts[reserve_id] += 1
            _, reserve_rated = _reserve_rating(reserve_id, ratings_by_judge)
            if (
                not reserve_rated
                and reserve_id not in assignment["unrated_judge_ids"]
            ):
                assignment["unrated_judge_ids"].append(reserve_id)
            interval = _slot_minutes(slot.get("time", ""))
            if interval:
                occupied.append((reserve_id, slot.get("date"), interval))

        assignment["status"] = (
            "needs_review"
            if any(
                panel["shortage"]
                for panel in assignment["panels"].values()
            )
            or assignment["reserve"]["judge_id"] is None
            else "proposed"
        )

    for assignment in assignments.values():
        proposed_ids = [
            user_id
            for panel in assignment["panels"].values()
            for user_id in panel["judge_ids"]
        ]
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
                sum(
                    len(panel["judge_ids"])
                    for panel in assignment["panels"].values()
                )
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
    invitations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    applications = tournament.get("applications") or []
    judge_clubs = tournament.get("judge_clubs") or {}
    application_by_id = {
        str(application["judge_id"]).upper(): application
        for application in applications
        if application.get("judge_id")
    }
    source_slots = {
        str(slot["id"]): slot
        for slot in tournament.get("schedule", [])
    }
    allocated_slots = allocation.get("slots", [])
    normalized_ratings = {
        str(judge_id).strip().upper(): ratings
        for judge_id, ratings in ratings_by_judge.items()
    }
    invitations_by_slot_judge = {
        (
            str(invitation.get("slot_id")),
            str(invitation.get("judge_id", "")).strip().upper(),
        ): invitation
        for invitation in invitations or []
    }
    declined_by_slot = {
        slot_id: {
            judge_id
            for (invitation_slot_id, judge_id), invitation
            in invitations_by_slot_judge.items()
            if invitation_slot_id == slot_id
            and invitation.get("status") == "declined"
        }
        for slot_id in {
            slot_id for slot_id, _ in invitations_by_slot_judge
        }
    }

    def assigned_ids(slot: dict[str, Any]) -> set[str]:
        return {
            str(judge_id).upper()
            for panel in slot["panels"].values()
            for judge_id in panel.get("judge_ids", [])
        } | (
            {str(slot["reserve"]["judge_id"]).upper()}
            if slot["reserve"].get("judge_id")
            else set()
        )

    def has_overlapping_assignment(
        judge_id: str,
        slot: dict[str, Any],
    ) -> bool:
        interval = _slot_minutes(slot.get("time", ""))
        for other in allocated_slots:
            if other["slot_id"] == slot["slot_id"]:
                continue
            if other.get("date") != slot.get("date"):
                continue
            if judge_id not in assigned_ids(other):
                continue
            if _overlaps(interval, _slot_minutes(other.get("time", ""))):
                return True
        return False

    def make_candidate(
        judge_id: str,
        panel: str,
        source: str,
        reason: str,
    ) -> dict[str, Any]:
        if panel == "reserve":
            score, rated = _reserve_rating(judge_id, normalized_ratings)
        else:
            score, rated = _judge_rating(judge_id, panel, normalized_ratings)
        candidate_club = (
            application_by_id.get(judge_id, {}).get("club")
            or normalized_ratings.get(judge_id, {}).get("club")
            or judge_clubs.get(judge_id)
        )
        application = application_by_id.get(judge_id, {})
        return {
            "judge_id": judge_id,
            "name": application.get("name") or "",
            "telegram": application.get("telegram") or "",
            "rating": round(score, 2) if rated else None,
            "unrated": not rated,
            "source": source,
            "reason": reason,
            "availability_confirmed": source == "application",
            "conflict_status": (
                "unknown"
                if not str(candidate_club or "").strip()
                else "checked"
            ),
        }

    allocated_by_id = {
        str(slot["slot_id"]): slot for slot in allocated_slots
    }
    invitation_warnings = []
    for (slot_id, judge_id), invitation in invitations_by_slot_judge.items():
        if invitation.get("status") != "accepted":
            continue
        slot = allocated_by_id.get(slot_id)
        if slot is None:
            invitation_warnings.append({
                "slot_id": slot_id,
                "judge_id": judge_id,
                "reason": "Слот больше не найден в расписании.",
            })
            continue

        collegium = str(invitation.get("collegium") or "")
        panel = slot["panels"].get(collegium)
        is_reserve = collegium == "reserve"
        assigned = assigned_ids(slot)
        if judge_id in assigned:
            already_in_role = (
                judge_id in {
                    str(value).upper()
                    for value in (panel or {}).get("judge_ids", [])
                }
                if not is_reserve
                else str(slot["reserve"].get("judge_id") or "").upper()
                == judge_id
            )
            if already_in_role:
                continue
            invitation_warnings.append({
                "slot_id": slot_id,
                "judge_id": judge_id,
                "reason": "Судья уже назначен в этом слоте.",
            })
            continue

        source_slot = source_slots.get(slot_id, {})
        judge_club = (
            application_by_id.get(judge_id, {}).get("club")
            or judge_clubs.get(judge_id)
            or normalized_ratings.get(judge_id, {}).get("club")
        )
        if _has_club_conflict({"club": judge_club}, source_slot):
            invitation_warnings.append({
                "slot_id": slot_id,
                "judge_id": judge_id,
                "reason": "Клуб судьи совпадает с клубом игрока.",
            })
            continue
        if has_overlapping_assignment(judge_id, slot):
            invitation_warnings.append({
                "slot_id": slot_id,
                "judge_id": judge_id,
                "reason": "Судья назначен на пересекающийся по времени слот.",
            })
            continue

        if is_reserve:
            if slot["reserve"].get("judge_id") is not None:
                invitation_warnings.append({
                    "slot_id": slot_id,
                    "judge_id": judge_id,
                    "reason": "Место резерва в этом слоте уже занято.",
                })
                continue
            slot["reserve"]["judge_id"] = judge_id
            _, rated = _reserve_rating(judge_id, normalized_ratings)
        elif panel is not None and panel.get("shortage", 0) > 0:
            panel["judge_ids"].append(judge_id)
            panel["shortage"] -= 1
            _, rated = _judge_rating(
                judge_id,
                collegium,
                normalized_ratings,
            )
        else:
            invitation_warnings.append({
                "slot_id": slot_id,
                "judge_id": judge_id,
                "reason": "Место в выбранной коллегии уже заполнено.",
            })
            continue
        if not rated and judge_id not in slot["unrated_judge_ids"]:
            slot["unrated_judge_ids"].append(judge_id)

    allocation["invitation_warnings"] = invitation_warnings
    for slot in allocated_slots:
        proposed_ids = [
            judge_id
            for panel in slot["panels"].values()
            for judge_id in panel.get("judge_ids", [])
        ]
        reserve_id = slot["reserve"].get("judge_id")
        if reserve_id:
            proposed_ids.append(reserve_id)
        manual_ids = slot.get("manual_baseline", {}).get("judge_ids", [])
        slot["comparison"] = {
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

    all_candidate_ids: set[str] = set()
    needed_count = 0
    status_counts = {"green": 0, "yellow": 0, "red": 0}
    for slot in allocated_slots:
        slot_id = slot["slot_id"]
        source_slot = source_slots.get(slot_id, {})
        assigned = assigned_ids(slot)
        all_slot_candidates: set[str] = set()
        recommendations: dict[str, list[dict[str, Any]]] = {}
        candidate_counts: dict[str, int] = {}
        missing = sum(
            max(panel.get("shortage", 0), 0)
            for panel in slot["panels"].values()
        ) + (slot["reserve"].get("judge_id") is None)
        needed_count += missing

        for panel, panel_result in slot["panels"].items():
            if panel_result.get("shortage", 0) <= 0:
                recommendations[panel] = []
                candidate_counts[panel] = 0
                continue
            applicants = []
            for judge_id, application in application_by_id.items():
                if (
                    judge_id in assigned
                    or judge_id in declined_by_slot.get(slot_id, set())
                    or not judge_available(application, source_slot)
                    or _has_club_conflict(application, source_slot)
                    or has_overlapping_assignment(judge_id, slot)
                ):
                    continue
                candidate = make_candidate(
                    judge_id,
                    panel,
                    "application",
                    "свободен по заявке",
                )
                invitation = invitations_by_slot_judge.get((slot_id, judge_id))
                candidate["invitation_status"] = (
                    invitation.get("status") if invitation else None
                )
                candidate["invitation_collegium"] = (
                    invitation.get("collegium") if invitation else None
                )
                applicants.append(candidate)

            base_candidates = []
            for raw_judge_id, ratings in ratings_by_judge.items():
                judge_id = str(raw_judge_id).strip().upper()
                if (
                    not judge_id
                    or judge_id in application_by_id
                    or judge_id in assigned
                    or judge_id in declined_by_slot.get(slot_id, set())
                    or has_overlapping_assignment(judge_id, slot)
                    or _has_club_conflict(
                        {
                            "club": ratings.get("club")
                            or judge_clubs.get(judge_id)
                        },
                        source_slot,
                    )
                ):
                    continue
                if not any(
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and 1 <= value <= 3
                    for value in ratings.values()
                ):
                    continue
                candidate = make_candidate(
                    judge_id,
                    panel,
                    "base",
                    "заявки нет, доступность нужно подтвердить",
                )
                invitation = invitations_by_slot_judge.get((slot_id, judge_id))
                candidate["invitation_status"] = (
                    invitation.get("status") if invitation else None
                )
                candidate["invitation_collegium"] = (
                    invitation.get("collegium") if invitation else None
                )
                base_candidates.append(candidate)

            role_candidates = sorted(
                [*applicants, *base_candidates],
                key=lambda candidate: (
                    0 if candidate["source"] == "application" else 1,
                    -(candidate["rating"] or 0),
                    _candidate_order({"judge_id": candidate["judge_id"]}),
                ),
            )
            recommendations[panel] = role_candidates[:5]
            candidate_counts[panel] = len(role_candidates)
            all_slot_candidates.update(
                candidate["judge_id"] for candidate in role_candidates
            )

        if slot["reserve"].get("judge_id") is None:
            applicants = []
            for judge_id, application in application_by_id.items():
                if (
                    judge_id in assigned
                    or judge_id in declined_by_slot.get(slot_id, set())
                    or not judge_available(application, source_slot)
                    or _has_club_conflict(application, source_slot)
                    or has_overlapping_assignment(judge_id, slot)
                ):
                    continue
                candidate = make_candidate(
                    judge_id,
                    "reserve",
                    "application",
                    "свободен по заявке",
                )
                invitation = invitations_by_slot_judge.get((slot_id, judge_id))
                candidate["invitation_status"] = (
                    invitation.get("status") if invitation else None
                )
                candidate["invitation_collegium"] = (
                    invitation.get("collegium") if invitation else None
                )
                applicants.append(candidate)

            base_candidates = []
            for raw_judge_id, ratings in ratings_by_judge.items():
                judge_id = str(raw_judge_id).strip().upper()
                if (
                    not judge_id
                    or judge_id in application_by_id
                    or judge_id in assigned
                    or judge_id in declined_by_slot.get(slot_id, set())
                    or has_overlapping_assignment(judge_id, slot)
                    or _has_club_conflict(
                        {
                            "club": ratings.get("club")
                            or judge_clubs.get(judge_id)
                        },
                        source_slot,
                    )
                ):
                    continue
                if not any(
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and 1 <= value <= 3
                    for value in ratings.values()
                ):
                    continue
                candidate = make_candidate(
                    judge_id,
                    "reserve",
                    "base",
                    "заявки нет, доступность нужно подтвердить",
                )
                invitation = invitations_by_slot_judge.get((slot_id, judge_id))
                candidate["invitation_status"] = (
                    invitation.get("status") if invitation else None
                )
                candidate["invitation_collegium"] = (
                    invitation.get("collegium") if invitation else None
                )
                base_candidates.append(candidate)

            reserve_candidates = sorted(
                [*applicants, *base_candidates],
                key=lambda candidate: (
                    0 if candidate["source"] == "application" else 1,
                    -(candidate["rating"] or 0),
                    _candidate_order({"judge_id": candidate["judge_id"]}),
                ),
            )
            recommendations["reserve"] = reserve_candidates[:5]
            candidate_counts["reserve"] = len(reserve_candidates)
            all_slot_candidates.update(
                candidate["judge_id"]
                for candidate in reserve_candidates
            )
        else:
            recommendations["reserve"] = []
            candidate_counts["reserve"] = 0

        slot["missing"] = missing
        slot["candidates"] = recommendations
        slot["candidate_counts"] = candidate_counts
        slot["candidate_count"] = len(all_slot_candidates)
        if missing == 0:
            slot["status"] = "green"
        elif len(all_slot_candidates) >= missing:
            slot["status"] = "yellow"
        else:
            slot["status"] = "red"
        status_counts[slot["status"]] += 1
        all_candidate_ids.update(all_slot_candidates)

    allocation.setdefault("summary", {}).update({
        "green_slots": status_counts["green"],
        "yellow_slots": status_counts["yellow"],
        "red_slots": status_counts["red"],
        "problem_slot_count": status_counts["yellow"] + status_counts["red"],
        "allocated_judge_count": sum(
            len(assigned_ids(slot)) for slot in allocated_slots
        ),
    })
    assignment_counts = Counter(
        judge_id
        for slot in allocated_slots
        for judge_id in assigned_ids(slot)
    )
    allocation.setdefault("workload_summary", {}).update({
        "assigned_candidate_count": len(assignment_counts),
        "min_assignments": min(assignment_counts.values(), default=0),
        "max_assignments": max(assignment_counts.values(), default=0),
    })
    summary_candidates = []
    for judge_id in sorted(all_candidate_ids):
        ratings = normalized_ratings.get(judge_id, {})
        rated = [
            value for value in ratings.values()
            if isinstance(value, (int, float))
            and not isinstance(value, bool)
            and 1 <= value <= 3
        ]
        if rated:
            summary_candidates.append({
                "judge_id": judge_id,
                "average_rating": round(sum(rated) / len(rated), 2),
                "rated_criteria_count": len(rated),
                "ratings": ratings,
                "availability_confirmed": judge_id in application_by_id,
                "conflict_status": "unknown",
                "employment_status": "unknown",
            })
    summary_candidates.sort(
        key=lambda candidate: (
            -candidate["average_rating"],
            -candidate["rated_criteria_count"],
            candidate["judge_id"],
        )
    )
    recommendations = summary_candidates[:limit] if needed_count else []
    return {
        "needed_count": needed_count,
        "candidate_pool_size": len(all_candidate_ids),
        "rated_candidate_count": len(summary_candidates),
        "candidates": recommendations,
        "more_candidates_available": len(summary_candidates) > len(recommendations),
        "limit": limit,
        **status_counts,
    }
