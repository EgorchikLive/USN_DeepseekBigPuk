import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.services.allocator import (
    allocate_tournament,
    recommend_invitation_candidates,
)
from app.models.organizer_decision import OrganizerDecision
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
    assignments: dict[str, list[str]] = Field(default_factory=dict)
    allocation: dict | None = None


def _recommendation_context(
    allocation: dict[str, Any],
    selected_slot_id: str | None,
    invitation_recommendations: dict[str, Any],
) -> dict[str, Any]:
    slots = []
    selected_slot = None
    for slot in allocation["slots"]:
        panel = slot["panels"]["general"]
        summary = {
            "time": slot["time"],
            "phase": slot["phase"],
            "available_candidate_count": slot["available_candidate_count"],
            "required_judge_count": panel["required"],
            "recommended_judge_count": len(panel["judge_ids"]),
            "shortage": panel["shortage"],
            "reserve_filled": slot["reserve"]["judge_id"] is not None,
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
            "rated_candidate_count": invitation_recommendations[
                "candidate_pool_size"
            ],
            "recommended_candidate_count": len(
                invitation_recommendations["candidates"]
            ),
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
    if request.selected_slot_id and not any(
        slot["id"] == request.selected_slot_id
        for slot in tournament.get("schedule", [])
    ):
        raise HTTPException(status_code=404, detail="Слот не найден в турнире.")
    allocation = allocate_tournament(tournament)
    allocation["invitation_recommendations"] = recommend_invitation_candidates(
        tournament,
        allocation,
        await _get_judge_ratings(),
        selected_slot_id=request.selected_slot_id,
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
    known_slot_ids = {
        slot["id"] for slot in tournament.get("schedule", [])
    }
    unknown_slot_ids = set(request.assignments) - known_slot_ids
    if unknown_slot_ids:
        raise HTTPException(
            status_code=422,
            detail="В решении указаны слоты, отсутствующие в расписании.",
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


@router.post("/allocate")
async def run_allocation(
    request: AllocationRequest,
    db: Session = Depends(get_db),
):
    tournament = await _get_tournament(request.tournament_id, db)

    allocation = allocate_tournament(tournament)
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
    invitation_recommendations = recommend_invitation_candidates(
        tournament,
        allocation,
        await _get_judge_ratings(),
        selected_slot_id=request.selected_slot_id,
    )
    llm_matrix = [
        {
            "time": slot["time"],
            "phase": slot["phase"],
            "match_count": slot["match_count"],
            "assigned_judge_count": slot["assigned_judge_count"],
        }
        for slot in matrix
    ]
    llm_selected_slot = (
        {
            "time": selected_slot["time"],
            "phase": selected_slot["phase"],
            "match_count": selected_slot["match_count"],
            "assigned_judge_count": selected_slot["assigned_judge_count"],
        }
        if selected_slot
        else None
    )

    try:
        analysis = await generate_allocation_analysis(
            llm_matrix,
            summary,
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
