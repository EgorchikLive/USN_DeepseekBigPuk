import unittest

from app.services.allocator import (
    _phase_priority,
    allocate_tournament,
    judge_available,
    recommend_invitation_candidates,
    staffing_requirements,
)


def application(judge_id, answer="06:00-09:00", period="Прошу зарегистрировать"):
    return {
        "judge_id": judge_id,
        "availability": [{"period": period, "answer": answer}],
    }


def slot(slot_id="slot-1", time="06:20-06:55", phase="Группа A"):
    return {
        "id": slot_id,
        "time": time,
        "phase": phase,
        "match_count": 1,
        "participant_companies": [],
    }


class AllocatorTests(unittest.TestCase):
    def test_staffing_requirements_match_tournament_formats(self):
        self.assertEqual(
            staffing_requirements("Экспресс"),
            {"general": 5, "reserve": 1},
        )
        self.assertEqual(
            staffing_requirements("Классика"),
            {
                "hiring": 3,
                "negotiating": 3,
                "trusting": 3,
                "reserve": 1,
            },
        )

    def test_allocates_by_user_id_and_does_not_repeat_users(self):
        applications = [
            application(str(index))
            for index in range(1, 7)
        ]
        tournament = {
            "id": "tournament-01",
            "format": "Экспресс",
            "dates": ["13.06.2026"],
            "schedule": [slot()],
            "applications": applications,
        }

        result = allocate_tournament(tournament)
        assignment = result["slots"][0]
        assigned = assignment["panels"]["general"]["judge_ids"]

        self.assertEqual(len(assigned), 5)
        self.assertEqual(len(set(assigned)), 5)
        self.assertEqual(assigned, ["1", "2", "3", "4", "5"])
        self.assertEqual(assignment["reserve"]["judge_id"], "6")

    def test_balances_assignments_across_available_judges(self):
        applicants = [
            application(str(index), answer="06:00-09:00")
            for index in range(12)
        ]
        tournament = {
            "id": "tournament-01",
            "format": "Экспресс",
            "dates": ["13.06.2026"],
            "schedule": [
                slot("slot-1", "06:20-06:55"),
                slot("slot-2", "06:55-07:30"),
            ],
            "applications": applicants,
        }

        result = allocate_tournament(tournament)
        assignments = {
            assignment["slot_id"]: assignment
            for assignment in result["slots"]
        }
        first_slot_ids = (
            assignments["slot-1"]["panels"]["general"]["judge_ids"]
            + [assignments["slot-1"]["reserve"]["judge_id"]]
        )
        second_slot_ids = (
            assignments["slot-2"]["panels"]["general"]["judge_ids"]
            + [assignments["slot-2"]["reserve"]["judge_id"]]
        )

        self.assertEqual(first_slot_ids, [str(index) for index in range(6)])
        self.assertEqual(second_slot_ids, [str(index) for index in range(6, 12)])
        self.assertEqual(
            result["workload_summary"]["assigned_candidate_count"],
            12,
        )
        self.assertEqual(result["workload_summary"]["min_assignments"], 1)
        self.assertEqual(result["workload_summary"]["max_assignments"], 1)

    def test_classic_fills_three_collegia_by_their_own_ratings(self):
        applicants = [
            application(str(index))
            for index in range(11)
        ]
        tournament = {
            "id": "tournament-01",
            "format": "Классика",
            "dates": ["13.06.2026"],
            "schedule": [{
                **slot(),
                "judge_ids": ["0", "9"],
            }],
            "applications": applicants,
        }
        ratings = {
            "0": {"hiring": 3, "negotiating": 1, "trusting": 1},
            "1": {"hiring": 1, "negotiating": 3, "trusting": 1},
            "2": {"hiring": 1, "negotiating": 1, "trusting": 3},
            **{
                str(index): {
                    "hiring": 2,
                    "negotiating": 2,
                    "trusting": 2,
                }
                for index in range(3, 11)
            },
        }

        result = allocate_tournament(tournament, ratings)
        assignment = result["slots"][0]

        self.assertEqual(
            set(assignment["panels"]),
            {"hiring", "negotiating", "trusting"},
        )
        self.assertEqual(assignment["panels"]["hiring"]["judge_ids"][0], "0")
        self.assertEqual(
            assignment["panels"]["negotiating"]["judge_ids"][0],
            "1",
        )
        self.assertEqual(assignment["panels"]["trusting"]["judge_ids"][0], "2")
        assigned = [
            judge_id
            for panel in assignment["panels"].values()
            for judge_id in panel["judge_ids"]
        ]
        self.assertEqual(len(assigned), 9)
        self.assertEqual(len(set(assigned + [assignment["reserve"]["judge_id"]])), 10)
        self.assertEqual(
            assignment["comparison"]["retained_judge_ids"],
            [judge_id for judge_id in ["0", "9"] if judge_id in assigned or judge_id == assignment["reserve"]["judge_id"]],
        )

    def test_express_uses_hard_negotiating_rating(self):
        applicants = [application(str(index)) for index in range(7)]
        tournament = {
            "id": "tournament-01",
            "format": "Экспресс",
            "dates": ["13.06.2026"],
            "schedule": [slot()],
            "applications": applicants,
        }
        ratings = {
            str(index): {
                "hard_negotiating": 3 if index == 6 else 1,
                "hiring": 1,
                "negotiating": 1,
                "trusting": 1,
            }
            for index in range(7)
        }

        assignment = allocate_tournament(tournament, ratings)["slots"][0]

        self.assertEqual(assignment["panels"]["general"]["judge_ids"][0], "6")
        self.assertEqual(len(assignment["panels"]["general"]["judge_ids"]), 5)

    def test_excludes_club_conflicts_and_marks_unrated_assignments(self):
        applicants = [
            application(
                f"JUDGE_{index:03d}",
                answer="06:00-09:00",
            )
            for index in range(10)
        ]
        applicants[0]["club"] = "Школа Бета"
        applicants[1]["club"] = "Самостоятельно"
        tournament = {
            "id": "tournament-01",
            "format": "Классика",
            "dates": ["13.06.2026"],
            "schedule": [{
                **slot(),
                "participant_companies": ["Школа Бета", "Самостоятельно"],
            }],
            "applications": applicants,
        }

        assignment = allocate_tournament(tournament)["slots"][0]
        assigned = {
            judge_id
            for panel in assignment["panels"].values()
            for judge_id in panel["judge_ids"]
        }
        assigned.add(assignment["reserve"]["judge_id"])

        self.assertIn("JUDGE_000", assignment["excluded_by_conflict"])
        self.assertNotIn("JUDGE_000", assigned)
        self.assertIn("JUDGE_001", assigned)
        self.assertEqual(len(assignment["unrated_judge_ids"]), 9)

    def test_same_time_assignments_can_reuse_a_judge_on_different_dates(self):
        judge = application("JUDGE_001", period="13 июня 2026, 14 июня 2026")
        tournament = {
            "id": "tournament-01",
            "format": "Экспресс",
            "dates": ["13.06.2026", "14.06.2026"],
            "schedule": [
                {**slot("day-1"), "date": "13.06.2026"},
                {**slot("day-2"), "date": "14.06.2026"},
            ],
            "applications": [judge],
        }

        result = allocate_tournament(tournament)

        self.assertEqual(
            [
                assignment["panels"]["general"]["judge_ids"]
                for assignment in result["slots"]
            ],
            [["JUDGE_001"], ["JUDGE_001"]],
        )

    def test_availability_requires_matching_time_and_date(self):
        judge = application(
            "JUDGE_001",
            answer="06:00-07:00",
            period="Регистрация на 13 июня 2026",
        )

        self.assertFalse(judge_available(judge, slot(time="07:00-07:30")))
        self.assertFalse(judge_available(
            judge,
            {**slot(), "date": "14.06.2026"},
        ))
        self.assertTrue(judge_available(
            judge,
            {**slot(), "date": "13.06.2026"},
        ))

    def test_availability_reads_multiple_blocks_and_includes_block_end(self):
        judge = application(
            "JUDGE_001",
            answer=(
                "06:00-08:40 1/8 финала., "
                "09:00-11:30 1/8 финала., "
                "11:50-14:20 полуфиналы"
            ),
        )

        self.assertTrue(judge_available(
            judge,
            slot(time="10:00-10:30"),
        ))
        self.assertTrue(judge_available(
            judge,
            slot(time="14:20-14:55"),
        ))
        self.assertFalse(judge_available(
            application("JUDGE_002", answer="14:40-18:30 полуфиналы"),
            slot(time="14:20-14:55"),
        ))
        self.assertTrue(judge_available(
            application("JUDGE_003", answer="09:00-11:30 этап"),
            slot(time="11:15-12:10"),
        ))

    def test_not_participating_answer_is_unavailable(self):
        self.assertFalse(judge_available(
            application(
                "JUDGE_001",
                answer="Не участвую 13 июня 2026",
                period="13 июня 2026",
            ),
            {**slot(), "date": "13.06.2026"},
        ))

    def test_phase_priority_does_not_confuse_playoff_rounds_with_final(self):
        self.assertEqual(_phase_priority(slot(phase="Финал")), 0)
        self.assertEqual(_phase_priority(slot(phase="Поединок за III место")), 1)
        self.assertEqual(_phase_priority(slot(phase="1/2 финала")), 2)
        self.assertEqual(_phase_priority(slot(phase="1/4 финала")), 3)
        self.assertEqual(_phase_priority(slot(phase="1/8 финала")), 4)
        self.assertEqual(_phase_priority(slot(phase="Групповой этап")), 5)

    def test_final_slots_get_priority_and_overlapping_slots_do_not_reuse_judges(self):
        judge = application("JUDGE_001")
        tournament = {
            "id": "tournament-01",
            "format": "Экспресс",
            "dates": ["13.06.2026"],
            "schedule": [
                slot("group", "06:20-06:55", "Группа A"),
                slot("final", "06:30-07:00", "Финал"),
            ],
            "applications": [judge],
        }

        result = allocate_tournament(tournament)
        assignments = {item["slot_id"]: item for item in result["slots"]}

        self.assertEqual(
            assignments["final"]["panels"]["general"]["judge_ids"],
            ["JUDGE_001"],
        )
        self.assertEqual(
            assignments["group"]["panels"]["general"]["judge_ids"],
            [],
        )

    def test_multi_day_availability_is_not_assumed_for_an_undated_slot(self):
        tournament = {
            "id": "tournament-01",
            "format": "Экспресс",
            "dates": ["13.06.2026", "14.06.2026"],
            "schedule": [slot()],
            "applications": [
                application(
                    "JUDGE_001",
                    answer="06:00-09:00",
                    period="Регистрация на 13 июня 2026",
                )
            ],
        }

        result = allocate_tournament(tournament)

        self.assertEqual(
            result["slots"][0]["panels"]["general"]["judge_ids"],
            [],
        )

    def test_ranks_invitation_candidates_by_rating_and_marks_unknowns(self):
        tournament = {
            "applications": [
                application(
                    "JUDGE_APPLIED",
                    answer="06:00-09:00",
                    period="13 июня 2026",
                ),
                application(
                    "JUDGE_ASSIGNED",
                    answer="06:00-09:00",
                    period="13 июня 2026",
                ),
            ],
            "schedule": [{
                **slot(),
                "date": "13.06.2026",
            }],
        }
        allocation = {
            "slots": [{
                "slot_id": "slot-1",
                "date": "13.06.2026",
                "time": "06:20-06:55",
                "panels": {
                    "general": {
                        "shortage": 1,
                        "judge_ids": ["JUDGE_ASSIGNED"],
                    },
                },
                "reserve": {"judge_id": "JUDGE_RESERVE"},
            }],
        }

        result = recommend_invitation_candidates(
            tournament,
            allocation,
            {
                "JUDGE_APPLIED": {"hiring": 3},
                "JUDGE_ASSIGNED": {"hiring": 3},
                "JUDGE_RESERVE": {"hiring": 3},
                "JUDGE_002": {"hard_negotiating": 2},
                "JUDGE_003": {"hard_negotiating": 3, "trusting": 3},
                "JUDGE_004": {"hiring": 4},
            },
            selected_slot_id="slot-1",
        )

        self.assertEqual(result["needed_count"], 1)
        self.assertEqual(result["candidate_pool_size"], 3)
        self.assertEqual(
            [candidate["judge_id"] for candidate in result["candidates"]],
            ["JUDGE_003", "JUDGE_APPLIED", "JUDGE_002"],
        )
        self.assertEqual(result["candidates"][0]["average_rating"], 3.0)
        self.assertFalse(result["candidates"][0]["availability_confirmed"])
        self.assertEqual(result["candidates"][0]["conflict_status"], "unknown")
        self.assertEqual(result["candidates"][0]["employment_status"], "unknown")
        slot_result = allocation["slots"][0]
        self.assertEqual(slot_result["status"], "yellow")
        self.assertEqual(
            [candidate["judge_id"] for candidate in slot_result["candidates"]["general"]],
            ["JUDGE_APPLIED", "JUDGE_003", "JUDGE_002"],
        )
        self.assertTrue(slot_result["candidates"]["general"][0]["unrated"])
        self.assertEqual(result["yellow"], 1)

    def test_does_not_suggest_invitations_when_there_is_no_shortage(self):
        result = recommend_invitation_candidates(
            {"applications": [], "schedule": []},
            {
                "slots": [{
                    "slot_id": "slot-1",
                    "panels": {
                        "general": {
                            "shortage": 0,
                            "judge_ids": ["JUDGE_ASSIGNED"],
                        },
                    },
                    "reserve": {"judge_id": "JUDGE_ASSIGNED"},
                }],
            },
            {"JUDGE_001": {"hiring": 3}},
        )

        self.assertEqual(result["needed_count"], 0)
        self.assertEqual(result["candidates"], [])

    def test_candidate_status_excludes_applicants_with_club_conflicts(self):
        candidate = application(
            "JUDGE_CONFLICT",
            answer="06:00-09:00",
            period="13 июня 2026",
        )
        candidate["club"] = "Команда Альфа"
        tournament = {
            "applications": [candidate],
            "judge_clubs": {
                "JUDGE_BASE_CONFLICT": "Команда Альфа",
            },
            "schedule": [{
                **slot(),
                "date": "13.06.2026",
                "participant_companies": ["Команда Альфа"],
            }],
        }
        allocation = {
            "summary": {},
            "slots": [{
                "slot_id": "slot-1",
                "date": "13.06.2026",
                "time": "06:20-06:55",
                "panels": {
                    "general": {
                        "shortage": 1,
                        "judge_ids": [],
                    },
                },
                "reserve": {"judge_id": None},
            }],
        }

        result = recommend_invitation_candidates(
            tournament,
            allocation,
            {
                "JUDGE_CONFLICT": {"hard_negotiating": 3},
                "JUDGE_BASE_CONFLICT": {"hard_negotiating": 3},
            },
        )

        self.assertEqual(allocation["slots"][0]["candidates"]["general"], [])
        self.assertEqual(allocation["slots"][0]["status"], "red")
        self.assertEqual(result["red"], 1)

    def test_candidate_lists_exclude_judges_assigned_to_overlapping_slots(self):
        applicants = [
            application(
                judge_id,
                answer="06:00-09:00",
                period="13 июня 2026",
            )
            for judge_id in ("JUDGE_BUSY", "JUDGE_FREE")
        ]
        tournament = {
            "applications": applicants,
            "schedule": [
                {**slot("current"), "date": "13.06.2026"},
                {**slot("overlap", "06:30-07:00"), "date": "13.06.2026"},
            ],
        }
        allocation = {
            "summary": {},
            "slots": [
                {
                    "slot_id": "current",
                    "date": "13.06.2026",
                    "time": "06:20-06:55",
                    "panels": {
                        "general": {"shortage": 1, "judge_ids": []},
                    },
                    "reserve": {"judge_id": "JUDGE_RESERVE"},
                },
                {
                    "slot_id": "overlap",
                    "date": "13.06.2026",
                    "time": "06:30-07:00",
                    "panels": {
                        "general": {
                            "shortage": 0,
                            "judge_ids": ["JUDGE_BUSY"],
                        },
                    },
                    "reserve": {"judge_id": None},
                },
            ],
        }

        recommend_invitation_candidates(
            tournament,
            allocation,
            {
                "JUDGE_BUSY": {"hard_negotiating": 3},
                "JUDGE_FREE": {"hard_negotiating": 2},
            },
        )

        candidates = allocation["slots"][0]["candidates"]["general"]
        self.assertEqual(
            [candidate["judge_id"] for candidate in candidates],
            ["JUDGE_FREE"],
        )

    def test_accepted_invitation_fills_open_seat_and_declined_is_not_resuggested(self):
        tournament = {
            "applications": [],
            "schedule": [{
                **slot("slot-1"),
                "date": "13.06.2026",
            }],
        }
        accepted_allocation = {
            "summary": {},
            "workload_summary": {},
            "slots": [{
                "slot_id": "slot-1",
                "date": "13.06.2026",
                "time": "06:20-06:55",
                "panels": {
                    "general": {
                        "required": 1,
                        "judge_ids": [],
                        "shortage": 1,
                    },
                },
                "reserve": {"judge_id": "JUDGE_RESERVE", "required": 1},
                "unrated_judge_ids": [],
                "manual_baseline": {"judge_ids": []},
            }],
        }

        recommend_invitation_candidates(
            tournament,
            accepted_allocation,
            {},
            invitations=[{
                "slot_id": "slot-1",
                "judge_id": "JUDGE_ACCEPTED",
                "collegium": "general",
                "status": "accepted",
            }],
        )

        accepted_slot = accepted_allocation["slots"][0]
        self.assertEqual(
            accepted_slot["panels"]["general"]["judge_ids"],
            ["JUDGE_ACCEPTED"],
        )
        self.assertEqual(accepted_slot["status"], "green")
        self.assertEqual(accepted_slot["missing"], 0)

        declined_allocation = {
            "summary": {},
            "workload_summary": {},
            "slots": [{
                "slot_id": "slot-1",
                "date": "13.06.2026",
                "time": "06:20-06:55",
                "panels": {
                    "general": {
                        "required": 1,
                        "judge_ids": [],
                        "shortage": 1,
                    },
                },
                "reserve": {"judge_id": "JUDGE_RESERVE", "required": 1},
                "unrated_judge_ids": [],
                "manual_baseline": {"judge_ids": []},
            }],
        }
        recommend_invitation_candidates(
            tournament,
            declined_allocation,
            {
                "JUDGE_DECLINED": {"hard_negotiating": 3},
                "JUDGE_NEXT": {"hard_negotiating": 2},
            },
            invitations=[{
                "slot_id": "slot-1",
                "judge_id": "JUDGE_DECLINED",
                "collegium": "general",
                "status": "declined",
            }],
        )

        self.assertEqual(
            [
                candidate["judge_id"]
                for candidate in declined_allocation["slots"][0]["candidates"]["general"]
            ],
            ["JUDGE_NEXT"],
        )

if __name__ == "__main__":
    unittest.main()
