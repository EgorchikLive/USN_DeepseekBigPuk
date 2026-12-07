import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.invitation import Invitation
from app.models.organizer_decision import OrganizerDecision
from app.services.allocator import (
    allocate_tournament,
    recommend_invitation_candidates,
    staffing_requirements,
)
from app.services.llm_assistant import (
    LLMNotConfiguredError,
    LLMServiceError,
    generate_allocation_analysis,
)
from app.services.usn_api import USNAPIError, get_judge_ratings, get_tournament

router = APIRouter()


class AllocationRequest(BaseModel):
    tournament_id: str = Field(min_length=1, max_length=40)
    action: Literal["analyze", "recalculate"] = "analyze"
    selected_slot_id: str | None = None


class OrganizerDecisionRequest(BaseModel):
    assignments: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    allocation: dict | None = None


class InvitationUpdateRequest(BaseModel):
    slot_id: str = Field(min_length=1, max_length=100)
    judge_id: str = Field(min_length=1, max_length=100)
    collegium: Literal[
        "hiring",
        "negotiating",
        "trusting",
        "general",
        "reserve",
    ]
    status: Literal["proposed", "sent", "accepted", "declined"]


def _ensure_not_past(tournament: dict[str, Any]) -> None:
    if tournament.get("is_past"):
        raise HTTPException(
            status_code=409,
            detail="Турнир уже прошел, доступен только просмотр",
        )


def _list_invitations(db: Session, tournament_id: str) -> list[Invitation]:
    return db.scalars(
        select(Invitation)
        .where(Invitation.tournament_id == tournament_id)
        .order_by(Invitation.updated_at, Invitation.judge_id)
    ).all()


def _invitation_records(
    db: Session,
    tournament_id: str,
) -> list[dict[str, Any]]:
    return [
        invitation.to_dict()
        for invitation in _list_invitations(db, tournament_id)
    ]


def _recommendation_context(
    allocation: dict[str, Any],
    selected_slot_id: str | None,
    invitation_recommendations: dict[str, Any],
) -> dict[str, Any]:
    slots = []
    selected_slot = None
    for slot in allocation["slots"]:
        panels = slot["panels"]
        panel_context = {
            name: {
                "required": panel["required"],
                "assigned": len(panel["judge_ids"]),
                "missing": panel["shortage"],
                "candidate_count": slot.get("candidate_counts", {}).get(name, 0),
            }
            for name, panel in panels.items()
        }
        reserve_candidates = slot.get("candidates", {}).get("reserve", [])
        candidate_count = slot.get("candidate_count", 0)
        missing_count = sum(
            panel["shortage"] for panel in panels.values()
        ) + int(slot["reserve"]["judge_id"] is None)
        summary = {
            "date": slot.get("date"),
            "time": slot["time"],
            "phase": slot["phase"],
            "panels": panel_context,
            "reserve": {
                "required": slot["reserve"]["required"],
                "filled": slot["reserve"]["judge_id"] is not None,
                "missing": int(slot["reserve"]["judge_id"] is None),
                "candidate_count": len(reserve_candidates),
            },
            "missing_count": missing_count,
            "candidate_count": candidate_count,
            "candidate_deficit": max(missing_count - candidate_count, 0),
            "excluded_by_club_count": len(slot["excluded_by_conflict"]),
            "excluded_reason": "совпадение клуба с участником",
            "status": slot["status"],
        }
        slots.append(summary)
        if slot["slot_id"] == selected_slot_id:
            selected_slot = summary

    return {
        "requirements": allocation["requirements"],
        "workload": allocation["workload_summary"],
        "slots": slots,
        "selected_slot": selected_slot,
        "invitation_summary": {
            "needed_count": invitation_recommendations["needed_count"],
            "candidate_pool_size": invitation_recommendations[
                "candidate_pool_size"
            ],
            "rated_candidate_count": invitation_recommendations[
                "rated_candidate_count"
            ],
            "recommended_candidate_count": len(
                invitation_recommendations["candidates"]
            ),
            "slot_status_counts": {
                "green": invitation_recommendations["green"],
                "yellow": invitation_recommendations["yellow"],
                "red": invitation_recommendations["red"],
            },
        },
    }


async def _get_tournament(
    tournament_id: str,
    db: Session,
) -> dict[str, Any]:
    try:
        tournament = await get_tournament(tournament_id, db)
    except USNAPIError as exc:
        status_code = (
            404 if exc.upstream_status_code == 404 else exc.status_code
        )
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    return tournament


async def _get_judge_ratings() -> dict[str, dict[str, float]]:
    try:
        return await get_judge_ratings()
    except USNAPIError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/allocation/propose")
async def propose_allocation(
    request: AllocationRequest,
    db: Session = Depends(get_db),
):
    tournament = await _get_tournament(request.tournament_id, db)
    _ensure_not_past(tournament)
    if request.selected_slot_id and not any(
        slot["id"] == request.selected_slot_id
        for slot in tournament.get("schedule", [])
    ):
        raise HTTPException(status_code=404, detail="Слот не найден в турнире.")
    ratings_by_judge = await _get_judge_ratings()
    allocation = allocate_tournament(tournament, ratings_by_judge)
    invitations = _invitation_records(db, request.tournament_id)
    allocation["invitations"] = invitations
    allocation["invitation_recommendations"] = recommend_invitation_candidates(
        tournament,
        allocation,
        ratings_by_judge,
        selected_slot_id=request.selected_slot_id,
        invitations=invitations,
    )
    return allocation


@router.get("/allocation/{tournament_id}/decisions")
async def get_organizer_decision(
    tournament_id: str,
    db: Session = Depends(get_db),
):
    await _get_tournament(tournament_id, db)
    decision = db.scalar(
        select(OrganizerDecision).where(
            OrganizerDecision.tournament_id == tournament_id
        )
    )
    return {"decision": decision.to_dict() if decision else None}


@router.put("/allocation/{tournament_id}/decisions")
async def save_organizer_decision(
    tournament_id: str,
    request: OrganizerDecisionRequest,
    db: Session = Depends(get_db),
):
    tournament = await _get_tournament(tournament_id, db)
    _ensure_not_past(tournament)
    known_slot_ids = {
        slot["id"] for slot in tournament.get("schedule", [])
    }
    unknown_slot_ids = set(request.assignments) - known_slot_ids
    if unknown_slot_ids:
        raise HTTPException(
            status_code=422,
            detail="В решении указаны слоты, отсутствующие в расписании.",
        )
    requirements = staffing_requirements(tournament.get("format", ""))
    allowed_roles = set(requirements) | {"unassigned"}
    for role_assignments in request.assignments.values():
        if set(role_assignments) - allowed_roles:
            raise HTTPException(
                status_code=422,
                detail="В решении указана коллегия, отсутствующая в формате турнира.",
            )
        assigned_ids = []
        for role, judge_ids in role_assignments.items():
            if (
                any(not judge_id.strip() for judge_id in judge_ids)
                or len(judge_ids) != len(set(judge_ids))
                or (
                    role != "unassigned"
                    and len(judge_ids) > requirements[role]
                )
            ):
                raise HTTPException(
                    status_code=422,
                    detail="В решении есть пустые, повторяющиеся или лишние назначения.",
                )
            assigned_ids.extend(judge_ids)
        if len(assigned_ids) != len(set(assigned_ids)):
            raise HTTPException(
                status_code=422,
                detail="Один судья не может занимать несколько мест в одном слоте.",
            )

    decision = db.scalar(
        select(OrganizerDecision).where(
            OrganizerDecision.tournament_id == tournament_id
        )
    )
    if decision is None:
        decision = OrganizerDecision(tournament_id=tournament_id)
        db.add(decision)

    decision.assignments = request.assignments
    decision.allocation = request.allocation
    decision.status = "draft"
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Решение по турниру уже изменено другим организатором.",
        ) from exc
    db.refresh(decision)
    return {"decision": decision.to_dict()}


@router.get("/allocation/{tournament_id}/invitations")
async def get_invitations(
    tournament_id: str,
    db: Session = Depends(get_db),
):
    await _get_tournament(tournament_id, db)
    return {
        "invitations": [
            invitation.to_dict()
            for invitation in _list_invitations(db, tournament_id)
        ],
    }


@router.put("/allocation/{tournament_id}/invitations")
async def update_invitation(
    tournament_id: str,
    request: InvitationUpdateRequest,
    db: Session = Depends(get_db),
):
    tournament = await _get_tournament(tournament_id, db)
    _ensure_not_past(tournament)
    slot = next(
        (
            slot for slot in tournament.get("schedule", [])
            if slot["id"] == request.slot_id
        ),
        None,
    )
    if slot is None or slot.get("match_count", 0) <= 0:
        raise HTTPException(status_code=404, detail="Игровой слот не найден.")
    valid_collegia = set(staffing_requirements(tournament.get("format", "")))
    if request.collegium not in valid_collegia:
        raise HTTPException(
            status_code=422,
            detail="Эта коллегия не предусмотрена форматом турнира.",
        )

    judge_id = request.judge_id.strip().upper()
    existing = db.scalar(
        select(Invitation).where(
            Invitation.tournament_id == tournament_id,
            Invitation.slot_id == request.slot_id,
            Invitation.judge_id == judge_id,
        )
    )
    current_records = _invitation_records(db, tournament_id)
    new_record = {
        "tournament_id": tournament_id,
        "slot_id": request.slot_id,
        "judge_id": judge_id,
        "collegium": request.collegium,
        "status": request.status,
    }
    current_records = [
        record for record in current_records
        if not (
            record["slot_id"] == request.slot_id
            and record["judge_id"] == judge_id
        )
    ]
    current_records.append(new_record)

    if request.status == "accepted":
        ratings_by_judge = await _get_judge_ratings()
        allocation = allocate_tournament(tournament, ratings_by_judge)
        recommend_invitation_candidates(
            tournament,
            allocation,
            ratings_by_judge,
            invitations=current_records,
        )
        warning = next(
            (
                item for item in allocation["invitation_warnings"]
                if item["slot_id"] == request.slot_id
                and item["judge_id"] == judge_id
            ),
            None,
        )
        if warning:
            raise HTTPException(status_code=409, detail=warning["reason"])

    invitation = existing or Invitation(
        tournament_id=tournament_id,
        slot_id=request.slot_id,
        judge_id=judge_id,
    )
    invitation.collegium = request.collegium
    invitation.status = request.status
    db.add(invitation)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Приглашение уже изменено другим организатором.",
        ) from exc
    db.refresh(invitation)
    return {"invitation": invitation.to_dict()}


@router.post("/allocate")
async def run_allocation(
    request: AllocationRequest,
    db: Session = Depends(get_db),
):
    tournament = await _get_tournament(request.tournament_id, db)
    _ensure_not_past(tournament)

    ratings_by_judge = await _get_judge_ratings()
    allocation = allocate_tournament(tournament, ratings_by_judge)
    matrix = [
        {
            "slot_id": slot["id"],
            "time": slot["time"],
            "phase": slot["phase"],
            "match_count": slot["match_count"],
            "assigned_judge_count": slot["assigned_judge_count"],
        }
        for slot in tournament["schedule"]
    ]
    game_slots = [slot for slot in matrix if slot["match_count"] > 0]
    summary = {
        "tournament": tournament["title"],
        "format": tournament["format"],
        "dates": tournament["dates"],
        "schedule_block_count": len(matrix),
        "game_slot_count": len(game_slots),
        "slots_with_assignments": sum(
            slot["assigned_judge_count"] > 0 for slot in game_slots
        ),
        "slots_without_assignments": sum(
            slot["assigned_judge_count"] == 0 for slot in game_slots
        ),
        "assigned_judges_total": sum(
            slot["assigned_judge_count"] for slot in matrix
        ),
        "judge_application_count": len(tournament["applications"]),
        "problematic_slots_recorded": bool(tournament["problematic_slots"]),
    }
    selected_slot = None
    if request.selected_slot_id:
        selected_slot = next(
            (slot for slot in matrix if slot["slot_id"] == request.selected_slot_id),
            None,
        )
        if selected_slot is None:
            raise HTTPException(status_code=404, detail="Слот не найден в турнире.")
    invitations = _invitation_records(db, request.tournament_id)
    invitation_recommendations = recommend_invitation_candidates(
        tournament,
        allocation,
        ratings_by_judge,
        selected_slot_id=request.selected_slot_id,
        invitations=invitations,
    )
    allocation["invitations"] = invitations
    proposed_slots = allocation["slots"]
    llm_matrix = [
        {
            "time": slot["time"],
            "phase": slot["phase"],
            "match_count": slot["match_count"],
            "assigned_judge_count": sum(
                len(panel["judge_ids"])
                for panel in slot["panels"].values()
            ) + int(slot["reserve"]["judge_id"] is not None),
        }
        for slot in proposed_slots
    ]
    proposed_selected_slot = next(
        (
            slot for slot in proposed_slots
            if slot["slot_id"] == request.selected_slot_id
        ),
        None,
    )
    llm_selected_slot = (
        {
            "time": proposed_selected_slot["time"],
            "phase": proposed_selected_slot["phase"],
            "match_count": proposed_selected_slot["match_count"],
            "assigned_judge_count": sum(
                len(panel["judge_ids"])
                for panel in proposed_selected_slot["panels"].values()
            ) + int(proposed_selected_slot["reserve"]["judge_id"] is not None),
        }
        if proposed_selected_slot
        else None
    )
    llm_summary = {
        **summary,
        "assigned_judges_total": allocation["summary"]["allocated_judge_count"],
        "slots_without_assignments": sum(
            slot["missing"] == sum(
                panel["required"] for panel in slot["panels"].values()
            ) + slot["reserve"]["required"]
            for slot in proposed_slots
        ),
        "green_slots": invitation_recommendations["green"],
        "yellow_slots": invitation_recommendations["yellow"],
        "red_slots": invitation_recommendations["red"],
    }

    try:
        analysis = await generate_allocation_analysis(
            llm_matrix,
            llm_summary,
            request.action,
            selected_slot=llm_selected_slot,
            recommendations=_recommendation_context(
                allocation,
                request.selected_slot_id,
                invitation_recommendations,
            ),
        )
    except LLMNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "analysis_id": str(uuid.uuid4()),
        "matrix": matrix,
        "summary": summary,
        "allocation": allocation,
        "invitation_recommendations": invitation_recommendations,
        "justification": analysis,
    }
