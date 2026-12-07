from io import BytesIO
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from app.services.spreadsheet_data import (
    SpreadsheetDataError,
    SpreadsheetSettings,
    _spreadsheet_sources,
    get_spreadsheet_data,
    parse_workbook,
)


def sample_workbook() -> bytes:
    workbook = Workbook()
    schedule = workbook.active
    schedule.title = "КУБОК ВЫЗОВА 2026 экспресс"
    schedule["A1"] = "КУБОК ВЫЗОВА: экспресс"
    schedule["A4"] = "13.06.2026 Конференция"
    schedule["A8"] = "13 июня 2026"
    schedule["M6"] = "Проблемные слоты: резерв на 06:55"
    for cell, value in {
        "A9": "Время",
        "B9": "№",
        "C9": "Игроки",
        "G9": "Судьи",
        "A10": "06:20-06:55\nГруппа А",
        "B10": 1,
        "C10": "Alpha vs Beta",
        "G10": "JUDGE_001 1",
        "G11": "JUDGE_002 2",
        "A12": "06:55-07:30\nГруппа B",
        "B12": 2,
        "G12": "JUDGE_003 1",
    }.items():
        schedule[cell] = value

    responses = workbook.create_sheet("Ответы судей Кубок вызова экспр")
    responses["C1"] = "Фамилия Имя"
    responses["D1"] = "ФИО"
    responses["F1"] = "Email"
    responses["H1"] = "Город"
    responses["I1"] = "Клуб"
    responses["J1"] = "Как Вас представить участникам турнира?"
    responses["K1"] = "Прошу зарегистрировать меня в качестве судьи 13 июня 2026"
    responses["L1"] = "Прошу зарегистрировать меня в качестве судьи 14 июня 2026"
    responses["M1"] = "Telegram"
    responses["B2"] = "PERSON NAME"
    responses["C2"] = "JUDGE_001"
    responses["D2"] = "Анна Судья"
    responses["F2"] = "private@example.test"
    responses["H2"] = "Москва"
    responses["I2"] = "Клуб"
    responses["J2"] = "Краткое представление"
    responses["K2"] = "06:20-06:55"
    responses["M2"] = "@judge_test"

    for sheet_name in ("Оценки ОС", "Оценки КС"):
        ratings = workbook.create_sheet(sheet_name)
        ratings.append([
            "ФИО судьи",
            "Нанимающийся",
            "Отправляющий на переговоры",
            "Доверяющий собственность",
            "Отправляющий на жесткие переговоры",
        ])
        ratings.append(["JUDGE_001", 3, 2, 1, 3])
        ratings.append(["JUDGE_002", 1, 3, 2, 1])

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


class SpreadsheetDataTests(unittest.TestCase):
    def test_parses_schedule_applications_and_aggregated_ratings(self):
        data = parse_workbook(sample_workbook())

        self.assertEqual(len(data["tournaments"]), 1)
        tournament = data["tournaments"][0]
        self.assertEqual(tournament["id"], "tournament-01")
        self.assertEqual(tournament["date"], "13.06.2026")
        self.assertEqual(tournament["dates"], ["13.06.2026", "14.06.2026"])
        self.assertEqual(tournament["problematic_slots"], "резерв на 06:55")
        self.assertEqual(len(tournament["schedule"]), 2)
        self.assertEqual(
            tournament["schedule"][0]["judge_ids"],
            ["JUDGE_001", "JUDGE_002"],
        )
        self.assertEqual(tournament["schedule"][0]["assigned_judge_count"], 2)
        self.assertEqual(tournament["schedule"][0]["date"], "13.06.2026")
        self.assertEqual(
            tournament["schedule"][0]["participants"],
            ["Alpha vs Beta"],
        )
        self.assertEqual(tournament["schedule"][1]["match_count"], 1)

        self.assertEqual(len(tournament["applications"]), 1)
        application = tournament["applications"][0]
        self.assertEqual(application["judge_id"], "JUDGE_001")
        self.assertEqual(application["name"], "Анна Судья")
        self.assertEqual(application["telegram"], "@judge_test")
        self.assertEqual(application["city"], "Москва")
        self.assertEqual(application["availability"][0]["answer"], "06:20-06:55")
        self.assertNotIn("PERSON NAME", repr(application))
        self.assertNotIn("private@example.test", repr(application))

        os_ratings = next(
            item for item in data["ratings_summary"] if item["sheet"] == "Оценки ОС"
        )
        self.assertEqual(os_ratings["rated_judge_count"], 2)
        self.assertEqual(os_ratings["criteria"][0]["average"], 2.0)
        self.assertEqual(
            os_ratings["criteria"][0]["scores"],
            {"1": 1, "2": 0, "3": 1},
        )
        self.assertEqual(
            data["ratings_by_judge"]["JUDGE_001"],
            {
                "hiring": 3.0,
                "negotiating": 2.0,
                "trusting": 1.0,
                "hard_negotiating": 3.0,
            },
        )

    def test_schedule_day_date_ignores_dates_in_problem_notes(self):
        workbook = load_workbook(BytesIO(sample_workbook()))
        schedule = workbook["КУБОК ВЫЗОВА 2026 экспресс"]
        schedule["A8"] = "21.03.2026 Конференция 1"
        schedule["M8"] = "Проблемные слоты: 21.03.2026 и 22.03.2026"
        output = BytesIO()
        workbook.save(output)

        tournament = parse_workbook(output.getvalue())["tournaments"][0]

        self.assertEqual(
            [slot["date"] for slot in tournament["schedule"]],
            ["21.03.2026", "21.03.2026"],
        )

    def test_duplicate_availability_header_dates_advance_one_day(self):
        workbook = load_workbook(BytesIO(sample_workbook()))
        responses = workbook["Ответы судей Кубок вызова экспр"]
        responses["L1"] = responses["K1"].value
        responses["L2"] = "08:00-10:00"
        output = BytesIO()
        workbook.save(output)

        tournament = parse_workbook(output.getvalue())["tournaments"][0]

        self.assertEqual(
            [entry["period"] for entry in tournament["applications"][0]["availability"]],
            ["13.06.2026", "14.06.2026"],
        )
        self.assertEqual(tournament["dates"], ["13.06.2026", "14.06.2026"])

    def test_response_sheet_is_matched_by_tournament_year_and_player_clubs(self):
        workbook = load_workbook(BytesIO(sample_workbook()))
        schedule = workbook["КУБОК ВЫЗОВА 2026 экспресс"]
        schedule.title = "КУБОК ВЫЗОВА 2027 классика"
        schedule["A1"] = "КУБОК ВЫЗОВА: классика"
        schedule["A4"] = "21.03.2027 Конференция"
        schedule["A10"] = "06:20-06:55\nГруппа А"
        schedule["C10"] = "PLAYER_01 vs PLAYER_02"

        responses = workbook["Ответы судей Кубок вызова экспр"]
        responses.title = "Ответы Вызова класс 2027"
        responses["K1"] = "Прошу зарегистрировать меня судьей 21 марта 2027"
        responses["L1"] = "Прошу зарегистрировать меня судьей 22 марта 2027"

        participants = workbook.create_sheet("Участники тест")
        participants.append(["ID игрока", "Клуб / школа"])
        participants.append(["PLAYER_01", "Школа Бета"])
        participants.append(["PLAYER_02", "Клуб Дельта"])
        output = BytesIO()
        workbook.save(output)

        tournament = parse_workbook(output.getvalue())["tournaments"][0]

        self.assertEqual(tournament["year"], 2027)
        self.assertEqual(len(tournament["applications"]), 1)
        self.assertEqual(
            tournament["schedule"][0]["participant_companies"],
            ["Школа Бета", "Клуб Дельта"],
        )

    def test_rejects_non_workbook_content(self):
        with self.assertRaises(SpreadsheetDataError):
            parse_workbook(b"not an xlsx file")


class SpreadsheetSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_primary_id_must_be_configured(self):
        settings = SpreadsheetSettings(
            USN_SPREADSHEET_ID="",
            USN_EXTRA_SPREADSHEET_IDS="",
        )

        with self.assertRaisesRegex(
            SpreadsheetDataError,
            "USN_SPREADSHEET_ID",
        ):
            await get_spreadsheet_data(settings)

    def test_empty_extra_ids_preserve_primary_source(self):
        settings = SpreadsheetSettings(
            USN_SPREADSHEET_ID="primary",
            USN_EXTRA_SPREADSHEET_IDS=" , ",
        )

        self.assertEqual(_spreadsheet_sources(settings), [("primary", "")])

    def test_extra_ids_are_deduplicated_and_numbered(self):
        settings = SpreadsheetSettings(
            USN_SPREADSHEET_ID="primary",
            USN_EXTRA_SPREADSHEET_IDS=" extra-a, , extra-b, primary, extra-a ",
        )

        self.assertEqual(
            _spreadsheet_sources(settings),
            [
                ("primary", ""),
                ("extra-a", "extra1-"),
                ("extra-b", "extra2-"),
            ],
        )

    async def test_tables_merge_with_prefixed_ids_and_averaged_ratings(self):
        extra_workbook = load_workbook(BytesIO(sample_workbook()))
        extra_workbook["Оценки ОС"]["B2"] = 1
        extra_workbook["Оценки КС"]["B2"] = 1
        extra_output = BytesIO()
        extra_workbook.save(extra_output)
        workbook_by_id = {
            "primary": sample_workbook(),
            "extra": extra_output.getvalue(),
        }
        requests = []

        class FakeResponse:
            def __init__(self, content):
                self.content = content

            def raise_for_status(self):
                return None

        class FakeClient:
            def __init__(self, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

            async def get(self, url):
                spreadsheet_id = url.split("/d/")[1].split("/")[0]
                requests.append(spreadsheet_id)
                return FakeResponse(workbook_by_id[spreadsheet_id])

        settings = SpreadsheetSettings(
            USN_SPREADSHEET_ID="primary",
            USN_EXTRA_SPREADSHEET_IDS="extra",
        )
        with (
            patch("app.services.spreadsheet_data._cache", {}),
            patch("app.services.spreadsheet_data.httpx.AsyncClient", FakeClient),
        ):
            data = await get_spreadsheet_data(settings, force_refresh=True)

        self.assertEqual(
            [tournament["id"] for tournament in data["tournaments"]],
            ["tournament-01", "extra1-tournament-01"],
        )
        self.assertEqual(
            data["tournaments"][1]["schedule"][0]["id"],
            "extra1-tournament-01-slot-1",
        )
        self.assertEqual(
            data["tournaments"][1]["applications"][0]["id"],
            "extra1-tournament-01-2-JUDGE_001",
        )
        self.assertEqual(
            data["ratings_by_judge"]["JUDGE_001"]["hiring"],
            2.0,
        )
        self.assertEqual(data["judge_clubs"]["JUDGE_001"], "Клуб")
        self.assertEqual(requests, ["primary", "extra"])

    async def test_each_table_has_an_independent_cache_entry(self):
        requests = []

        class FakeResponse:
            content = sample_workbook()

            def raise_for_status(self):
                return None

        class FakeClient:
            def __init__(self, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

            async def get(self, url):
                spreadsheet_id = url.split("/d/")[1].split("/")[0]
                requests.append(spreadsheet_id)
                return FakeResponse()

        settings = SpreadsheetSettings(
            USN_SPREADSHEET_ID="primary",
            USN_EXTRA_SPREADSHEET_IDS="extra",
        )
        with (
            patch("app.services.spreadsheet_data._cache", {}) as cache,
            patch("app.services.spreadsheet_data.httpx.AsyncClient", FakeClient),
        ):
            await get_spreadsheet_data(settings, force_refresh=True)
            cache.pop("extra")
            await get_spreadsheet_data(settings)

        self.assertEqual(requests, ["primary", "extra", "extra"])


if __name__ == "__main__":
    unittest.main()
