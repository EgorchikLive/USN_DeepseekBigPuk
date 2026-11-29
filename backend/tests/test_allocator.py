import unittest

from app.services.allocator import allocate_tournament, judge_available, staffing_requirements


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

    def test_allocates_lowest_rating_first_and_does_not_repeat_judges(self):
        applications = [
            application(f"JUDGE_{index:03d}")
            for index in range(1, 7)
        ]
        ratings = {
            f"JUDGE_{index:03d}": {
                "hiring": float(index % 3 + 1),
                "negotiating": float(index % 3 + 1),
                "trusting": float(index % 3 + 1),
            }
            for index in range(1, 7)
        }
        tournament = {
            "id": "tournament-01",
            "format": "Экспресс",
            "dates": ["13.06.2026"],
            "schedule": [slot()],
            "applications": applications,
        }

        result = allocate_tournament(tournament, ratings)
        assignment = result["slots"][0]
        assigned = assignment["panels"]["general"]["judge_ids"]

        self.assertEqual(len(assigned), 5)
        self.assertEqual(len(set(assigned)), 5)
        self.assertEqual(assignment["reserve"]["judge_id"], "JUDGE_005")
        self.assertEqual(
            assignment["panels"]["general"]["judge_ids"][:2],
            ["JUDGE_003", "JUDGE_006"],
        )

    def test_classic_assigns_three_per_collegium_and_one_reserve(self):
        applicants = [
            application(f"JUDGE_{index:03d}")
            for index in range(10)
        ]
        tournament = {
            "id": "tournament-01",
            "format": "Классика",
            "dates": ["13.06.2026"],
            "schedule": [{
                **slot(),
                "judge_ids": ["JUDGE_000", "JUDGE_009"],
            }],
            "applications": applicants,
        }

        result = allocate_tournament(tournament, {})
        assignment = result["slots"][0]

        self.assertEqual(
            {
                panel: len(details["judge_ids"])
                for panel, details in assignment["panels"].items()
            },
            {"hiring": 3, "negotiating": 3, "trusting": 3},
        )
        assigned = [
            judge_id
            for details in assignment["panels"].values()
            for judge_id in details["judge_ids"]
        ]
        self.assertEqual(len(set(assigned)), 9)
        self.assertEqual(assignment["reserve"]["judge_id"], "JUDGE_009")
        self.assertEqual(
            assignment["comparison"]["retained_judge_ids"],
            ["JUDGE_000", "JUDGE_009"],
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

        result = allocate_tournament(tournament, {})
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

        result = allocate_tournament(tournament, {})

        self.assertEqual(
            result["slots"][0]["panels"]["general"]["judge_ids"],
            [],
        )

    def test_company_conflict_excludes_a_judge(self):
        applicants = [
            {
                **application("JUDGE_CONFLICT"),
                "club": "USN Club",
            },
            application("JUDGE_CLEAR"),
        ]
        tournament = {
            "id": "tournament-01",
            "format": "Экспресс",
            "dates": ["13.06.2026"],
            "schedule": [{
                **slot(),
                "participants": ["Player from USN Club"],
            }],
            "applications": applicants,
        }

        result = allocate_tournament(tournament, {})
        assigned = result["slots"][0]["panels"]["general"]["judge_ids"]

        self.assertNotIn("JUDGE_CONFLICT", assigned)
        self.assertIn("JUDGE_CLEAR", assigned)


if __name__ == "__main__":
    unittest.main()
