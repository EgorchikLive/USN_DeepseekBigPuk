import json
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.main import app
from app.core.database import Base, get_db
from app.services.llm_assistant import (
    LLMNotConfiguredError,
    LLMServiceError,
    LLMSettings,
    generate_allocation_analysis,
)
from app.services.usn_api import USNAPIError


TOURNAMENT_DATA = {
    "tournaments": [{
        "id": "tournament-01",
        "title": "Кубок Вызова: экспресс",
        "source_sheet": "КУБОК ВЫЗОВА 2026 экспресс",
        "format": "Экспресс",
        "year": 2026,
        "date": "13.06.2026",
        "dates": ["13.06.2026"],
        "problematic_slots": "резерв на 06:55",
        "applications": [{
            "id": "tournament-01-2-JUDGE_001",
            "judge_id": "JUDGE_001",
        }],
        "schedule": [
            {
                "id": "tournament-01-slot-1",
                "time": "06:20–06:55",
                "phase": "Группа А",
                "match_count": 1,
                "assigned_judge_count": 2,
            },
            {
                "id": "tournament-01-slot-2",
                "time": "06:55–07:30",
                "phase": "Группа B",
                "match_count": 1,
                "assigned_judge_count": 0,
            },
        ],
    }],
}

LOCAL_TOURNAMENT_DATA = {
    "tournaments": [{
        "id": "tournament-01",
        "title": "Локальный турнир",
        "source_sheet": "Локальное расписание",
        "format": "Экспресс",
        "year": 2026,
        "date": "13.06.2099",
        "dates": ["13.06.2099"],
        "problematic_slots": None,
        "applications": [],
        "schedule": [{
            "id": "tournament-01-slot-1",
            "time": "06:20–06:55",
            "phase": "Группа А",
            "date": "13.06.2099",
            "match_count": 1,
            "match_numbers": ["1"],
            "judge_ids": [],
            "assigned_judge_count": 0,
        }],
    }],
}


class LLMIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def test_allocate_endpoint_uses_schedule_from_usn_api(self):
        analysis_mock = AsyncMock(return_value="Данные расписания проанализированы.")
        with (
            patch(
                "app.api.endpoints.ai_engine.get_tournament",
                new=AsyncMock(return_value=TOURNAMENT_DATA["tournaments"][0]),
            ),
            patch(
                "app.api.endpoints.ai_engine._invitation_records",
                return_value=[],
            ),
            patch(
                "app.api.endpoints.ai_engine.generate_allocation_analysis",
                new=analysis_mock,
            ),
        ):
            response = TestClient(app).post(
                "/api/v1/allocate",
                json={
                    "tournament_id": "tournament-01",
                    "selected_slot_id": "tournament-01-slot-2",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["matrix"][0]["assigned_judge_count"], 2)
        self.assertEqual(body["summary"]["slots_without_assignments"], 1)
        self.assertEqual(
            body["allocation"]["requirements"],
            {"general": 5, "reserve": 1},
        )
        self.assertEqual(body["allocation"]["summary"]["game_slot_count"], 2)
        self.assertEqual(body["justification"], "Данные расписания проанализированы.")
        self.assertEqual(
            analysis_mock.await_args.kwargs["selected_slot"]["time"],
            "06:55–07:30",
        )
        self.assertEqual(
            analysis_mock.await_args.kwargs["recommendations"]["selected_slot"][
                "time"
            ],
            "06:55–07:30",
        )
        self.assertNotIn(
            "slot_id",
            analysis_mock.await_args.kwargs["recommendations"]["selected_slot"],
        )
        self.assertNotIn(
            "slot_id",
            analysis_mock.await_args.kwargs["selected_slot"],
        )

    def test_allocate_endpoint_rejects_unknown_tournament(self):
        with patch(
            "app.api.endpoints.ai_engine.get_tournament",
            new=AsyncMock(
                side_effect=USNAPIError("Not found", status_code=404)
            ),
        ):
            response = TestClient(app).post(
                "/api/v1/allocate",
                json={"tournament_id": "unknown"},
            )

        self.assertEqual(response.status_code, 404)

    def test_allocate_endpoint_ranks_rated_invites_without_sending_ids_to_llm(self):
        analysis_mock = AsyncMock(return_value="Недобор резерва.")
        with (
            patch(
                "app.api.endpoints.ai_engine.get_tournament",
                new=AsyncMock(return_value=TOURNAMENT_DATA["tournaments"][0]),
            ),
            patch(
                "app.api.endpoints.ai_engine._invitation_records",
                return_value=[],
            ),
            patch(
                "app.api.endpoints.ai_engine.get_judge_ratings",
                new=AsyncMock(return_value={
                    "JUDGE_001": {"hiring": 1.0},
                    "JUDGE_002": {"hiring": 3.0, "trusting": 3.0},
                    "JUDGE_003": {"hiring": 2.0},
                }),
            ),
            patch(
                "app.api.endpoints.ai_engine.generate_allocation_analysis",
                new=analysis_mock,
            ),
        ):
            response = TestClient(app).post(
                "/api/v1/allocate",
                json={"tournament_id": "tournament-01"},
            )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        invites = body["invitation_recommendations"]
        self.assertGreater(invites["needed_count"], 0)
        self.assertEqual(
            [candidate["judge_id"] for candidate in invites["candidates"]],
            ["JUDGE_002", "JUDGE_003"],
        )
        llm_recommendations = analysis_mock.await_args.kwargs["recommendations"]
        self.assertEqual(
            llm_recommendations["invitation_summary"][
                "recommended_candidate_count"
            ],
            2,
        )
        self.assertNotIn("JUDGE_002", json.dumps(llm_recommendations))
        self.assertNotIn("hiring", json.dumps(llm_recommendations))

    def test_propose_allocation_does_not_require_llm(self):
        with patch(
            "app.api.endpoints.ai_engine.get_tournament",
            new=AsyncMock(return_value=TOURNAMENT_DATA["tournaments"][0]),
        ), patch(
            "app.api.endpoints.ai_engine._invitation_records",
            return_value=[],
        ):
            response = TestClient(app).post(
                "/api/v1/allocation/propose",
                json={"tournament_id": "tournament-01"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["requirements"],
            {"general": 5, "reserve": 1},
        )
        self.assertEqual(response.json()["summary"]["game_slot_count"], 2)

    def test_past_tournament_rejects_allocation_and_decision_changes(self):
        past_tournament = {
            **TOURNAMENT_DATA["tournaments"][0],
            "is_past": True,
        }
        with patch(
            "app.api.endpoints.ai_engine.get_tournament",
            new=AsyncMock(return_value=past_tournament),
        ):
            client = TestClient(app)
            proposal = client.post(
                "/api/v1/allocation/propose",
                json={"tournament_id": "tournament-01"},
            )
            analysis = client.post(
                "/api/v1/allocate",
                json={"tournament_id": "tournament-01"},
            )
            decision = client.put(
                "/api/v1/allocation/tournament-01/decisions",
                json={"assignments": {}},
            )

        for response in (proposal, analysis, decision):
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(
                response.json()["detail"],
                "Турнир уже прошел, доступен только просмотр",
            )

    def test_spreadsheet_fallback_saves_and_lists_local_voter_registration(self):
        test_engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(test_engine)
        test_session = sessionmaker(bind=test_engine, expire_on_commit=False)

        def override_get_db():
            session = test_session()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        try:
            with (
                patch.dict(os.environ, {"USN_DATA_SOURCE": "spreadsheet"}),
                patch(
                    "app.services.usn_api.get_spreadsheet_data",
                    new=AsyncMock(return_value=LOCAL_TOURNAMENT_DATA),
                ),
            ):
                client = TestClient(app)
                response = client.post(
                    "/api/v1/registration/",
                    json={
                        "competition_id": "tournament-01",
                        "email": "local-voter@example.com",
                        "phone": "+70000000000",
                        "full_name": "Локальный Участник",
                        "club": "USN",
                        "city": "Москва",
                        "current_role": "Voter",
                        "time_slot_ids": [1],
                    },
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["storage_mode"], "local")

                profile_response = client.post(
                    "/api/v1/registration/check-email",
                    json={
                        "competition_id": "tournament-01",
                        "email": "local-voter@example.com",
                    },
                )
                self.assertTrue(profile_response.json()["exists"])
                self.assertIsNone(profile_response.json()["registration"])

                tournament_response = client.get(
                    "/api/v1/spreadsheet/tournaments/tournament-01"
                )
                self.assertEqual(tournament_response.status_code, 200)
                application = tournament_response.json()["applications"][0]
                self.assertTrue(application["judge_id"].startswith("LOCAL_"))
                self.assertEqual(application["user_id"], application["judge_id"])
                self.assertEqual(
                    application["availability"][0]["answer"],
                    "06:20–06:55",
                )
                allocation_response = client.post(
                    "/api/v1/allocation/propose",
                    json={"tournament_id": "tournament-01"},
                )
                self.assertEqual(allocation_response.status_code, 200)
                self.assertTrue(
                    allocation_response.json()["slots"][0]["panels"]["general"][
                        "judge_ids"
                    ][0].startswith("LOCAL_")
                )
        finally:
            app.dependency_overrides.pop(get_db, None)
            test_engine.dispose()

    def test_organizer_decision_is_saved_and_loaded_from_database(self):
        test_engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(test_engine)
        test_session = sessionmaker(bind=test_engine, expire_on_commit=False)

        def override_get_db():
            session = test_session()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        try:
            with patch(
                "app.api.endpoints.ai_engine.get_tournament",
                new=AsyncMock(return_value=TOURNAMENT_DATA["tournaments"][0]),
            ):
                client = TestClient(app)
                response = client.put(
                    "/api/v1/allocation/tournament-01/decisions",
                    json={
                        "assignments": {
                            "tournament-01-slot-1": {
                                "general": ["JUDGE_001"],
                                "reserve": [],
                            },
                        },
                        "allocation": {"slots": []},
                    },
                )
                invalid = client.put(
                    "/api/v1/allocation/tournament-01/decisions",
                    json={
                        "assignments": {
                            "tournament-01-slot-1": {
                                "general": [
                                    f"JUDGE_{index:03}"
                                    for index in range(1, 7)
                                ],
                                "reserve": [],
                            },
                        },
                    },
                )
                loaded = client.get(
                    "/api/v1/allocation/tournament-01/decisions",
                )
        finally:
            app.dependency_overrides.pop(get_db, None)
            test_engine.dispose()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(
            loaded.json()["decision"]["assignments"],
            {
                "tournament-01-slot-1": {
                    "general": ["JUDGE_001"],
                    "reserve": [],
                },
            },
        )
        self.assertEqual(loaded.json()["decision"]["status"], "draft")

    def test_accepted_invitation_persists_and_fills_proposed_slot(self):
        test_engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(test_engine)
        test_session = sessionmaker(bind=test_engine, expire_on_commit=False)

        def override_get_db():
            session = test_session()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        try:
            with (
                patch(
                    "app.api.endpoints.ai_engine.get_tournament",
                    new=AsyncMock(return_value=TOURNAMENT_DATA["tournaments"][0]),
                ),
                patch(
                    "app.api.endpoints.ai_engine.get_judge_ratings",
                    new=AsyncMock(return_value={}),
                ),
            ):
                client = TestClient(app)
                updated = client.put(
                    "/api/v1/allocation/tournament-01/invitations",
                    json={
                        "slot_id": "tournament-01-slot-1",
                        "judge_id": "JUDGE_002",
                        "collegium": "general",
                        "status": "accepted",
                    },
                )
                loaded = client.get(
                    "/api/v1/allocation/tournament-01/invitations",
                )
                proposal = client.post(
                    "/api/v1/allocation/propose",
                    json={"tournament_id": "tournament-01"},
                )
        finally:
            app.dependency_overrides.pop(get_db, None)
            test_engine.dispose()

        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["invitation"]["status"], "accepted")
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(
            loaded.json()["invitations"][0]["judge_id"],
            "JUDGE_002",
        )
        self.assertEqual(proposal.status_code, 200, proposal.text)
        self.assertIn(
            "JUDGE_002",
            proposal.json()["slots"][0]["panels"]["general"]["judge_ids"],
        )

    def test_allocate_endpoint_reports_missing_llm_config(self):
        with (
            patch(
                "app.api.endpoints.ai_engine.get_tournament",
                new=AsyncMock(return_value=TOURNAMENT_DATA["tournaments"][0]),
            ),
            patch(
                "app.api.endpoints.ai_engine._invitation_records",
                return_value=[],
            ),
            patch(
                "app.api.endpoints.ai_engine.generate_allocation_analysis",
                new=AsyncMock(
                    side_effect=LLMNotConfiguredError("LLM не настроен")
                ),
            ),
        ):
            response = TestClient(app).post(
                "/api/v1/allocate",
                json={"tournament_id": "tournament-01"},
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "LLM не настроен")

    def test_tournament_endpoints_serve_usn_api_records(self):
        tournament = TOURNAMENT_DATA["tournaments"][0]
        with (
            patch(
                "app.api.endpoints.spreadsheet.load_tournaments",
                new=AsyncMock(return_value=[{
                    **tournament,
                    "schedule_slot_count": 2,
                    "judge_application_count": 1,
                }]),
            ),
            patch(
                "app.api.endpoints.spreadsheet.load_tournament",
                new=AsyncMock(return_value=tournament),
            ),
            patch(
                "app.api.endpoints.spreadsheet.load_applications",
                new=AsyncMock(return_value=tournament["applications"]),
            ),
        ):
            client = TestClient(app)
            tournaments = client.get("/api/v1/spreadsheet/tournaments")
            detail = client.get(
                "/api/v1/spreadsheet/tournaments/tournament-01"
            )
            applications = client.get(
                "/api/v1/spreadsheet/tournaments/tournament-01/applications"
            )
            application_detail = client.get(
                "/api/v1/spreadsheet/tournaments/tournament-01/applications/"
                "tournament-01-2-JUDGE_001"
            )
            all_applications = client.get("/api/v1/spreadsheet/applications")

        self.assertEqual(tournaments.status_code, 200)
        self.assertEqual(
            tournaments.json()["tournaments"][0]["schedule_slot_count"],
            2,
        )
        self.assertEqual(detail.json()["schedule"][0]["time"], "06:20–06:55")
        self.assertEqual(
            applications.json()["applications"][0]["judge_id"],
            "JUDGE_001",
        )
        self.assertEqual(
            application_detail.json()["id"],
            "tournament-01-2-JUDGE_001",
        )
        self.assertEqual(
            all_applications.json()["applications"][0]["judge_id"],
            "JUDGE_001",
        )

    def test_registration_creates_external_profile_and_application(self):
        email = "test-participant@example.com"
        participant = {
            "id": 44,
            "email": email,
            "first_name": "Test",
            "last_name": "Participant",
            "phone": "+79990000000",
            "city": "Москва",
            "club": "USN",
        }
        with (
            patch(
                "app.api.endpoints.registrations.get_tournament",
                new=AsyncMock(return_value=TOURNAMENT_DATA["tournaments"][0]),
            ),
            patch(
                "app.api.endpoints.registrations.get_participant_by_email",
                new=AsyncMock(return_value=None),
            ) as participant_lookup,
            patch(
                "app.api.endpoints.registrations.list_external_applications",
                new=AsyncMock(return_value=[]),
            ),
            patch(
                "app.api.endpoints.registrations.create_participant",
                new=AsyncMock(return_value=participant),
            ) as participant_create,
            patch(
                "app.api.endpoints.registrations.submit_application",
                new=AsyncMock(return_value={
                    "id": 88,
                    "user_id": 44,
                    "status": "pending",
                    "created_at": "2026-12-03T19:00:00Z",
                }),
            ) as application_submit,
        ):
            response = TestClient(app).post(
                "/api/v1/registration/",
                json={
                    "competition_id": "101",
                    "email": email.upper(),
                    "full_name": "Participant Test",
                    "phone": "+79990000000",
                    "city": "Москва",
                    "club": "USN",
                    "current_role": "Player",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["competition_id"], "101")
        self.assertEqual(response.json()["id"], "88")
        self.assertEqual(response.json()["user_id"], 44)
        participant_lookup.assert_awaited_once()
        participant_create.assert_awaited_once()
        self.assertEqual(
            participant_create.await_args.args[0]["first_name"],
            "Test",
        )
        self.assertEqual(
            application_submit.await_args.args[0],
            {
                "user_id": 44,
                "competition_id": 101,
                "role": "player",
            },
        )

    def test_voter_registration_sends_selected_external_time_slot_ids(self):
        participant = {
            "id": 44,
            "email": "voter@example.com",
            "first_name": "Test",
            "last_name": "Voter",
            "phone": "+79990000000",
            "city": "Москва",
            "club": "USN",
        }
        tournament = {
            **TOURNAMENT_DATA["tournaments"][0],
            "schedule": [{
                "id": "201",
                "time_slot_id": 201,
                "time": "06:20–06:55",
                "date": "13.06.2026",
                "match_count": 1,
            }],
        }
        with (
            patch(
                "app.api.endpoints.registrations.get_tournament",
                new=AsyncMock(return_value=tournament),
            ),
            patch(
                "app.api.endpoints.registrations.get_participant_by_email",
                new=AsyncMock(return_value=participant),
            ),
            patch(
                "app.api.endpoints.registrations.list_external_applications",
                new=AsyncMock(return_value=[]),
            ),
            patch(
                "app.api.endpoints.registrations.update_participant",
                new=AsyncMock(return_value=participant),
            ),
            patch(
                "app.api.endpoints.registrations.submit_application",
                new=AsyncMock(return_value={
                    "id": 89,
                    "user_id": 44,
                    "status": "pending",
                }),
            ) as application_submit,
        ):
            response = TestClient(app).post(
                "/api/v1/registration/",
                json={
                    "competition_id": "101",
                    "email": "voter@example.com",
                    "full_name": "Voter Test",
                    "phone": "+79990000000",
                    "city": "Москва",
                    "club": "USN",
                    "current_role": "Judge",
                    "time_slot_ids": [201],
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            application_submit.await_args.args[0],
            {
                "user_id": 44,
                "competition_id": 101,
                "role": "voter",
                "time_slot_ids": [201],
            },
        )

    def test_email_check_looks_up_profile_by_email(self):
        participant = {
            "id": 44,
            "email": "voter@example.com",
            "first_name": "Test",
            "last_name": "Voter",
            "phone": "+79990000000",
            "city": "Москва",
            "club": "USN",
        }
        with patch(
            "app.api.endpoints.registrations.get_participant_by_email",
            new=AsyncMock(return_value=participant),
        ) as profile_lookup:
            response = TestClient(app).post(
                "/api/v1/registration/check-email",
                json={
                    "competition_id": "101",
                    "email": "voter@example.com",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["exists"])
        self.assertEqual(
            response.json()["registration"]["id"],
            44,
        )
        profile_lookup.assert_awaited_once_with("voter@example.com")

    def test_llm_settings_accepts_provider_key_alias(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-key"}):
            settings = LLMSettings(
                _env_file=None,
                LLM_PROVIDER="openai-compatible",
            )

        self.assertEqual(settings.LLM_API_KEY, "test-key")

    async def test_yandex_provider_requires_key_and_folder_id(self):
        with self.assertRaisesRegex(
            LLMNotConfiguredError,
            "YANDEX_API_KEY и YANDEX_FOLDER_ID",
        ):
            await generate_allocation_analysis(
                matrix=[],
                summary={},
                action="analyze",
                settings=LLMSettings(
                    _env_file=None,
                    LLM_PROVIDER="yandex",
                    YANDEX_API_KEY="",
                    YANDEX_FOLDER_ID="",
                ),
            )

    async def test_sends_yandex_chat_completion_request(self):
        captured_request = {}

        async def handler(request):
            captured_request["url"] = str(request.url)
            captured_request["authorization"] = request.headers["Authorization"]
            captured_request["body"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Расписание сбалансировано."}}]},
            )

        result = await generate_allocation_analysis(
            matrix=[],
            summary={},
            action="analyze",
            settings=LLMSettings(
                _env_file=None,
                LLM_PROVIDER="yandex",
                YANDEX_API_KEY="test-yandex-key",
                YANDEX_FOLDER_ID="test-folder",
            ),
            transport=httpx.MockTransport(handler),
        )

        self.assertEqual(
            captured_request["url"],
            "https://ai.api.cloud.yandex.net/v1/chat/completions",
        )
        self.assertEqual(captured_request["authorization"], "Api-Key test-yandex-key")
        self.assertEqual(
            captured_request["body"]["model"],
            "gpt://test-folder/yandexgpt-5.1",
        )
        self.assertEqual(captured_request["body"]["max_completion_tokens"], 700)
        self.assertEqual(result, "Расписание сбалансировано.")

    async def test_llm_receives_schedule_aggregates_without_identifiers(self):
        request_payload = {}

        async def handler(request):
            nonlocal request_payload
            request_payload = json.loads(request.content)
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Вывод готов."}}]},
            )

        await generate_allocation_analysis(
            matrix=[{
                "slot_id": "slot-1",
                "time": "06:20–06:55",
                "phase": "Группа А",
                "assigned_judge_count": 3,
            }],
            summary={"slot_count": 1, "slots_without_assignments": 0},
            action="analyze",
            settings=LLMSettings(
                _env_file=None,
                LLM_PROVIDER="openai-compatible",
                LLM_API_KEY="test-key",
                LLM_BASE_URL="https://llm.test",
            ),
            transport=httpx.MockTransport(handler),
            selected_slot={"time": "06:20–06:55"},
            recommendations={
                "requirements": {"general": 5, "reserve": 1},
                "workload": {
                    "available_candidate_count": 8,
                    "assigned_candidate_count": 5,
                    "min_assignments": 1,
                    "max_assignments": 1,
                    "min_relative_load": 0.25,
                    "max_relative_load": 0.5,
                },
                "slots": [{
                    "date": "13.06.2026",
                    "time": "06:20–06:55",
                    "phase": "Группа А",
                    "panels": {
                        "general": {
                            "required": 5,
                            "assigned": 5,
                            "missing": 0,
                            "candidate_count": 0,
                        },
                    },
                    "reserve": {
                        "required": 1,
                        "filled": True,
                        "missing": 0,
                        "candidate_count": 0,
                    },
                    "missing_count": 0,
                    "candidate_count": 0,
                    "candidate_deficit": 0,
                    "excluded_by_club_count": 0,
                    "excluded_reason": "совпадение клуба с участником",
                    "status": "green",
                }],
                "selected_slot": {
                    "date": "13.06.2026",
                    "time": "06:20–06:55",
                    "phase": "Группа А",
                    "panels": {
                        "general": {
                            "required": 5,
                            "assigned": 5,
                            "missing": 0,
                            "candidate_count": 0,
                        },
                    },
                    "reserve": {
                        "required": 1,
                        "filled": True,
                        "missing": 0,
                        "candidate_count": 0,
                    },
                    "missing_count": 0,
                    "candidate_count": 0,
                    "candidate_deficit": 0,
                    "excluded_by_club_count": 0,
                    "excluded_reason": "совпадение клуба с участником",
                    "status": "green",
                },
                "invitation_summary": {
                    "needed_count": 1,
                    "rated_candidate_count": 2,
                    "recommended_candidate_count": 2,
                    "slot_status_counts": {
                        "green": 1,
                        "yellow": 0,
                        "red": 0,
                    },
                },
            },
        )

        user_content = request_payload["messages"][1]["content"]
        recommendation_content = json.loads(user_content)["recommendations"]
        self.assertEqual(
            recommendation_content["selected_slot"]["missing_count"],
            0,
        )
        self.assertNotIn("rating_summary", user_content)
        self.assertNotIn("slot-1", user_content)
        self.assertNotIn("JUDGE_", user_content)
        self.assertNotIn("@", user_content)
        self.assertNotIn("PERSON NAME", user_content)
        self.assertIn(
            "recommended_candidate_count",
            recommendation_content["invitation_summary"],
        )
        system_prompt = request_payload["messages"][0]["content"]
        self.assertIn("конфликт", system_prompt)
        self.assertIn("вручную", system_prompt)
        self.assertIn("3–5", system_prompt)

    async def test_reports_provider_errors(self):
        async def handler(_request):
            return httpx.Response(429, json={"error": "rate limited"})

        with self.assertRaisesRegex(LLMServiceError, "HTTP 429"):
            await generate_allocation_analysis(
                matrix=[],
                summary={},
                action="recalculate",
                settings=LLMSettings(
                    _env_file=None,
                    LLM_PROVIDER="openai-compatible",
                    LLM_API_KEY="test-key",
                    LLM_BASE_URL="https://llm.test",
                ),
                transport=httpx.MockTransport(handler),
            )


if __name__ == "__main__":
    unittest.main()
