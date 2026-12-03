import unittest

from app.services.allocator import (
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
            {"general": 9, "reserve": 1},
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

    def test_classic_uses_general_panel_without_profile_ratings(self):
        applicants = [
            application(str(index))
            for index in range(10)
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

        result = allocate_tournament(tournament)
        assignment = result["slots"][0]

        assigned = assignment["panels"]["general"]["judge_ids"]
        self.assertEqual(len(set(assigned)), 9)
        self.assertEqual(assigned, [str(index) for index in range(9)])
        self.assertEqual(assignment["reserve"]["judge_id"], "9")
        self.assertEqual(
            assignment["comparison"]["retained_judge_ids"],
            ["0", "9"],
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
            "applications": [application("JUDGE_APPLIED")],
            "schedule": [{
                **slot(),
                "judge_ids": ["JUDGE_ASSIGNED"],
            }],
        }
        allocation = {
            "slots": [{
                "slot_id": "slot-1",
                "panels": {"general": {"shortage": 0}},
                "reserve": {"judge_id": None},
            }],
        }

        result = recommend_invitation_candidates(
            tournament,
            allocation,
            {
                "JUDGE_APPLIED": {"hiring": 3},
                "JUDGE_ASSIGNED": {"hiring": 3},
                "JUDGE_002": {"hiring": 3, "trusting": 3},
                "JUDGE_003": {"hiring": 2, "negotiating": 2},
                "JUDGE_004": {"hiring": 4},
            },
            selected_slot_id="slot-1",
        )

        self.assertEqual(result["needed_count"], 1)
        self.assertEqual(result["candidate_pool_size"], 2)
        self.assertEqual(
            [candidate["judge_id"] for candidate in result["candidates"]],
            ["JUDGE_002", "JUDGE_003"],
        )
        self.assertEqual(result["candidates"][0]["average_rating"], 3.0)
        self.assertFalse(result["candidates"][0]["availability_confirmed"])
        self.assertEqual(result["candidates"][0]["conflict_status"], "unknown")
        self.assertEqual(result["candidates"][0]["employment_status"], "unknown")

    def test_does_not_suggest_invitations_when_there_is_no_shortage(self):
        result = recommend_invitation_candidates(
            {"applications": [], "schedule": []},
            {
                "slots": [{
                    "slot_id": "slot-1",
                    "panels": {"general": {"shortage": 0}},
                    "reserve": {"judge_id": "JUDGE_ASSIGNED"},
                }],
            },
            {"JUDGE_001": {"hiring": 3}},
        )

        self.assertEqual(result["needed_count"], 0)
        self.assertEqual(result["candidates"], [])

if __name__ == "__main__":
    unittest.main()
