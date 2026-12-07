from datetime import date, timedelta
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.services.usn_api import (
    USNAPIError,
    USNAPI,
    USNAPISettings,
    _normalize_tournament,
    _is_past,
    get_participant_by_email,
    participant_to_profile,
)


class USNAPIAdapterTests(unittest.TestCase):
    def test_normalizes_competition_slots_and_voter_profile(self):
        tournament = _normalize_tournament(
            {
                "id": 101,
                "name": "Кубок Вызова",
                "competition_type": "quick",
                "start_date": "2026-06-13",
                "end_date": "2026-06-13",
            },
            [
                {
                    "id": 501,
                    "start_time": "2026-06-13T06:20:00",
                    "end_time": "2026-06-13T06:55:00",
                },
                {
                    "id": 502,
                    "start_time": "2026-06-13T06:55:00",
                    "end_time": "2026-06-13T07:30:00",
                },
            ],
            [{
                "id": 201,
                "slot_day": "2026-06-13",
                "start_time": "06:20:00",
                "end_time": "06:55:00",
                "is_active": True,
            }],
            [
                {
                    "id": 701,
                    "user_id": 301,
                    "role": "voter",
                    "status": "pending",
                    "time_slot_id": 201,
                    "time_slot_ids": [201],
                    "profile": {
                        "first_name": "Анна",
                        "last_name": "Иванова",
                        "telegram": "@anna_judge",
                    },
                },
                {
                    "id": 702,
                    "user_id": 302,
                    "role": "player",
                    "status": "pending",
                    "time_slot_ids": [],
                },
            ],
        )

        self.assertEqual(tournament["id"], "101")
        self.assertEqual(tournament["format"], "Экспресс")
        self.assertEqual(tournament["schedule"][0]["match_ids"], [501])
        self.assertEqual(tournament["schedule"][0]["match_count"], 1)
        self.assertEqual(len(tournament["applications"]), 1)
        application = tournament["applications"][0]
        self.assertEqual(application["id"], "701")
        self.assertEqual(application["user_id"], 301)
        self.assertEqual(application["judge_id"], "301")
        self.assertEqual(
            application["availability"],
            [{"period": "13.06.2026", "answer": "06:20–06:55"}],
        )
        self.assertEqual(application["city"], "")
        self.assertEqual(application["name"], "Иванова Анна")
        self.assertEqual(application["telegram"], "@anna_judge")
        self.assertNotIn("ratings", tournament)

    def test_maps_external_profile_for_registration_form(self):
        profile = participant_to_profile({
            "id": 17,
            "email": "participant@example.com",
            "first_name": "Анна Сергеевна",
            "last_name": "Иванова",
            "phone": "+79990000000",
            "city": "Москва",
            "club": "USN",
        })

        self.assertEqual(profile["full_name"], "Иванова Анна Сергеевна")
        self.assertEqual(profile["club"], "USN")
        self.assertEqual(profile["id"], 17)

    def test_marks_tournament_past_only_after_its_last_day(self):
        yesterday = (date.today() - timedelta(days=1)).strftime("%d.%m.%Y")
        tomorrow = (date.today() + timedelta(days=1)).strftime("%d.%m.%Y")

        self.assertTrue(_is_past([yesterday]))
        self.assertFalse(_is_past([tomorrow]))


class USNAPIRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_api_uses_basic_auth_from_server_settings(self):
        authorization = None

        async def handler(request):
            nonlocal authorization
            authorization = request.headers["Authorization"]
            return httpx.Response(200, json={"ok": True})

        api = USNAPI(
            USNAPISettings(
                _env_file=None,
                USN_API_BASE_URL="https://api.example.test/api",
                USN_API_USERNAME="service-user",
                USN_API_PASSWORD="service-password",
            ),
            transport=httpx.MockTransport(handler),
        )

        self.assertEqual(await api.request("GET", "/health/"), {"ok": True})
        self.assertEqual(authorization, "Basic c2VydmljZS11c2VyOnNlcnZpY2UtcGFzc3dvcmQ=")

    async def test_missing_basic_auth_configuration_is_explicit(self):
        api = USNAPI(USNAPISettings(
            _env_file=None,
            USN_API_USERNAME="",
            USN_API_PASSWORD="",
        ))

        with self.assertRaises(USNAPIError) as raised:
            await api.request("GET", "/competitions/")

        self.assertEqual(raised.exception.status_code, 503)

    async def test_email_lookup_treats_upstream_not_found_as_new_profile(self):
        request = AsyncMock(side_effect=USNAPIError(
            "Внешний API вернул HTTP 404.",
            upstream_status_code=404,
        ))
        with patch("app.services.usn_api.USNAPI.request", new=request):
            profile = await get_participant_by_email("new@example.com")

        self.assertIsNone(profile)
        self.assertIn("/users/by-email/new%40example.com/", request.await_args.args)

    async def test_email_lookup_does_not_hide_other_api_errors(self):
        request = AsyncMock(side_effect=USNAPIError(
            "Внешний API вернул HTTP 403.",
            upstream_status_code=403,
        ))
        with patch("app.services.usn_api.USNAPI.request", new=request):
            with self.assertRaises(USNAPIError):
                await get_participant_by_email("user@example.com")


if __name__ == "__main__":
    unittest.main()
