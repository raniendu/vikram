import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from pydantic_ai.messages import TextPart, UserPromptPart
from pydantic_ai.models import override_allow_model_requests
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel
from starlette.testclient import TestClient

from vikram.agents import get_catalog
from vikram.web.server import create_app
from vikram.web.store import Schedule, Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.directory) / "data.db"
        self.db = Store(self.path)
        self.addCleanup(self.db.db.close)

    def test_schedule_claim_and_session_history_survive_restart(self):
        spec = Schedule(
            title="Morning",
            agent="vikram",
            prompt="Plan",
            start="2026-12-03T09:00",
            zone="America/Los_Angeles",
            frequency="weekdays",
        )
        now = datetime(2026, 12, 4, 17, 0, tzinfo=UTC)
        with self.db.db:
            self.db.db.execute(
                "INSERT INTO schedules VALUES (?,?,?,1)",
                ("sched", spec.model_dump_json(), now.isoformat()),
            )
        self.db.tick(now)
        self.db.tick(now)
        self.assertEqual(len(self.db.sessions()), 1)
        job = self.db.claim()
        self.assertIsNone(self.db.claim())
        self.db.finish(
            job,
            {
                "reply": {
                    "status": "completed",
                    "output": "OK",
                    "model": "model",
                    "model_requests": 1,
                },
                "history": [{"saved": "message"}],
            },
        )
        with self.db.db:
            self.db.enqueue(job["session_id"], "followup", "More")
            self.db.enqueue(job["session_id"], "followup", "More")
        other = Store(self.path)
        self.addCleanup(other.db.close)
        next_job = other.claim()
        self.assertEqual(json.loads(next_job["history"]), [{"saved": "message"}])
        self.assertEqual(other.schedules()[0]["next_run"], "2026-12-07T17:00:00+00:00")
        self.assertIsNone(other.claim())

    def test_dst_gap_and_fold(self):
        spec = Schedule(
            title="Daily",
            agent="coder",
            prompt="Review",
            start="2026-03-07T02:30",
            zone="America/Los_Angeles",
            frequency="daily",
        )
        self.assertEqual(
            spec.next_run(datetime(2026, 3, 8, tzinfo=UTC)), "2026-03-09T09:30:00+00:00"
        )
        fold = spec.model_copy(update={"start": datetime(2026, 11, 1, 1, 30)})
        self.assertEqual(
            fold.next_run(datetime(2026, 11, 1, tzinfo=UTC)),
            "2026-11-01T08:30:00+00:00",
        )
        self.assertEqual(
            fold.next_run(datetime(2026, 11, 1, 8, 31, tzinfo=UTC)),
            "2026-11-02T09:30:00+00:00",
        )


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.tmp), XDG_DATA_HOME=str(self.tmp))
        )
        self.enterContext(patch("pydantic_ai.BANNER_ENABLED", False))
        self.enterContext(override_allow_model_requests(False))
        get_catalog.cache_clear()
        self.addCleanup(get_catalog.cache_clear)
        self.enterContext(patch("vikram.web.server.worker", new=self.idle))
        app = create_app(self.tmp / "data", self.tmp)
        self.client = self.enterContext(TestClient(app, base_url="http://localhost"))

    @staticmethod
    async def idle(_store):
        import asyncio

        await asyncio.Future()

    def ag_ui_events(self, url, messages, tools=()):
        run_id = str(uuid4())
        response = self.client.post(
            url,
            json={
                "threadId": "chat",
                "runId": run_id,
                "messages": messages,
                "tools": tools,
                "state": {},
                "context": [],
                "forwardedProps": {},
            },
            headers={"Accept": "text/event-stream"},
        )
        response.raise_for_status()
        self.assertTrue(
            response.headers["content-type"].startswith("text/event-stream")
        )
        events = [
            json.loads(line[5:])
            for line in response.iter_lines()
            if line.startswith("data:")
        ]
        self.assertEqual(events[0]["type"], "RUN_STARTED")
        self.assertEqual(events[-1]["type"], "RUN_FINISHED")
        for event in (events[0], events[-1]):
            self.assertEqual((event["threadId"], event["runId"]), ("chat", run_id))
        return events

    def test_ag_ui_streams_for_default_and_selected_agent_with_client_history(self):
        agents = get_catalog().agents
        self.enterContext(
            agents["vikram"].override(
                model=TestModel(call_tools=[], custom_output_text="Hello from Vikram")
            )
        )
        history = []

        async def stream(messages, _info):
            history.extend(
                part.content
                for message in messages
                for part in message.parts
                if isinstance(part, (TextPart, UserPromptPart))
            )
            yield "Hello from coder"

        self.enterContext(
            agents["coder"].override(model=FunctionModel(stream_function=stream))
        )

        messages = [{"id": "prompt", "role": "user", "content": "Hello"}]

        def run(url):
            events = self.ag_ui_events(url, messages)
            return "".join(
                e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT"
            )

        reply = run("/api/ag-ui")
        self.assertEqual(reply, "Hello from Vikram")
        messages.extend(
            [
                {"id": "answer", "role": "assistant", "content": reply},
                {"id": "followup", "role": "user", "content": "Continue"},
            ]
        )
        self.assertEqual(run("/api/ag-ui/coder"), "Hello from coder")
        self.assertEqual(history, ["Hello", reply, "Continue"])
        self.assertEqual(self.client.get("/api/sessions").json(), [])

    def test_ag_ui_streams_a_client_tool_call(self):
        agent = get_catalog().agents["coder"]
        tool = {
            "name": "show_greeting",
            "description": "Show a greeting in the client.",
            "parameters": {"type": "object", "properties": {}},
        }
        with agent.override(model=TestModel(call_tools=["show_greeting"])):
            events = self.ag_ui_events(
                "/api/ag-ui/coder",
                [{"id": "prompt", "role": "user", "content": "Greet me"}],
                tools=[tool],
            )
        start = next(event for event in events if event["type"] == "TOOL_CALL_START")
        end = next(event for event in events if event["type"] == "TOOL_CALL_END")
        self.assertEqual(start["toolCallName"], "show_greeting")
        self.assertEqual(end["toolCallId"], start["toolCallId"])

    def test_ag_ui_rejects_invalid_requests_before_streaming(self):
        url = "/api/ag-ui"
        for status, options in [
            (403, {"json": {}, "headers": {"Origin": "https://outside.example"}}),
            (415, {"data": {"prompt": "Hello"}}),
            (413, {"json": {"messages": ["a" * 512_000]}}),
            (422, {"json": {"messages": []}}),
        ]:
            with self.subTest(status=status):
                self.assertEqual(self.client.post(url, **options).status_code, status)
        self.assertEqual(self.client.post(url + "/missing", json={}).status_code, 404)

    def test_sessions_are_isolated_and_inputs_are_constrained(self):
        def create(agent):
            response = self.client.post(
                "/api/sessions", json={"agent": agent, "title": "Notes"}
            )
            self.assertEqual(response.status_code, 201)
            return response.json()["id"]

        one, two = create("vikram"), create("coder")
        prompt = {"key": str(uuid4()), "prompt": "Hello"}
        for _ in range(2):
            self.assertEqual(
                self.client.post("/api/sessions/" + one, json=prompt).status_code, 202
            )
        self.assertEqual(
            len(self.client.get("/api/sessions/" + one).json()["turns"]), 1
        )
        self.assertEqual(self.client.get("/api/sessions/" + two).json()["turns"], [])
        self.assertEqual(
            self.client.post(
                "/api/sessions", json={"title": "X", "agent": "unknown"}
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/sessions/" + one,
                json=prompt,
                headers={"Origin": "https://outside.example"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                "/api/sessions", headers={"Host": "outside.example"}
            ).status_code,
            400,
        )

    def test_schedule_edit_pause_resume_and_agent_binding(self):
        sid = self.client.post(
            "/api/sessions", json={"agent": "coder", "title": "Review"}
        ).json()["id"]
        form = {
            "agent": "vikram",
            "title": "Daily",
            "prompt": "Review",
            "frequency": "daily",
            "session_id": sid,
            "zone": "America/Los_Angeles",
            "start": "2026-12-03T09:00",
        }
        self.assertEqual(self.client.post("/api/schedules", json=form).status_code, 422)
        form["agent"] = "coder"
        ident = self.client.post("/api/schedules", json=form).json()["id"]
        url = "/api/schedules/" + ident
        self.client.patch(url, json={"enabled": False}).raise_for_status()
        self.client.put(url, json={**form, "title": "Changed"}).raise_for_status()
        schedule = self.client.get("/api/schedules").json()[0]
        self.assertFalse(schedule["enabled"])
        self.assertIsNone(schedule["next_run"])
        self.assertEqual(schedule["title"], "Changed")
        self.client.patch(url, json={"enabled": True}).raise_for_status()
        self.assertTrue(self.client.get("/api/schedules").json()[0]["next_run"])


class SessionTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_confirmed_file_reads_enter_inspector(self):
        from pydantic_ai.messages import (
            FunctionToolCallEvent,
            FunctionToolResultEvent,
            ToolCallPart,
            ToolReturnPart,
        )

        from vikram.protocol import Failed
        from vikram.web.turn import SessionRequest, execute

        async def observed(_request, _history, observe, _token):
            for ident, path, outcome in [
                ("a", "guide.md", "success"),
                ("b", "missing.md", "failed"),
            ]:
                observe(
                    FunctionToolCallEvent(
                        ToolCallPart(
                            "read_skill_file",
                            {"skill": "docs", "path": path},
                            tool_call_id=ident,
                        ),
                        args_valid=True,
                    )
                )
                observe(
                    FunctionToolResultEvent(
                        ToolReturnPart(
                            "read_skill_file",
                            "private tool content",
                            tool_call_id=ident,
                            outcome=outcome,
                        )
                    )
                )
            return Failed(code="model_error", message="Model unavailable.")

        with patch("vikram.web.turn.run_turn", side_effect=observed):
            result = await execute(SessionRequest(version="1", prompt="Check"))
        self.assertEqual(result["files"], ["docs/guide.md"])
        self.assertEqual(len(result["tools"]), 2)
        self.assertNotIn("private tool content", json.dumps(result))
        self.assertNotIn("history", result)
