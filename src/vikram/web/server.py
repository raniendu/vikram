"""Serve the packaged UI and run queued sessions through Vikram's private CLI pipe."""

import asyncio
import fcntl
import json
import logging
import os
import sys
from collections.abc import Callable
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import uvicorn
from pydantic import Field, ValidationError
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_ai.usage import UsageLimits
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import DEFAULT_AGENT
from ..agents import get_catalog
from ..runtime import MODEL_REQUEST_LIMIT, RUN_TIMEOUT_SECONDS
from ..skills import skill_library
from .store import Input, Schedule, Session, Store

log = logging.getLogger(__name__)


class Prompt(Input):
    key: UUID
    prompt: str = Field(min_length=1, max_length=64000)


class Enabled(Input):
    enabled: bool


async def read_body[T](request: Request, parse: Callable[[bytes], T]) -> T:
    # Browser writes must be same-origin JSON. Keep the local endpoint safe
    # from cross-site forms and bound request memory before JSON decoding.
    if request.headers.get("origin") not in (None, str(request.base_url).rstrip("/")):
        raise HTTPException(403, "Cross-origin writes are disabled.")
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "Send application/json.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 512_000:
            raise HTTPException(413, "The request is too large.")
        body.extend(chunk)
    try:
        return parse(bytes(body))
    except ValidationError as exc:
        issue = exc.errors(include_input=False, include_url=False)[0]
        raise HTTPException(
            422, f"{'.'.join(map(str, issue['loc'])) or 'Request'}: {issue['msg']}"
        ) from exc


def require_agent(name):
    if name not in get_catalog().agents:
        raise HTTPException(422, "Choose an installed agent.")


async def run_cli(job):
    payload = {
        "version": "1",
        "agent": job["agent"],
        "prompt": job["prompt"],
        "history": json.loads(job["history"]),
    }
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "vikram.cli",
        "stdio",
        "--session",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(145):
            output, _ = await proc.communicate(json.dumps(payload).encode() + b"\n")
        if proc.returncode:
            raise RuntimeError("CLI process failed")
        return json.loads(output)
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()


async def worker(store):
    while True:
        store.tick(datetime.now(UTC))
        job = store.claim()
        if not job:
            await asyncio.sleep(0.5)
            continue
        try:
            store.finish(job, await run_cli(job))
        except Exception as exc:
            log.error(
                "Session worker failed for turn %s (%s)", job["id"], type(exc).__name__
            )
            store.finish(
                job,
                {
                    "reply": {
                        "status": "failed",
                        "message": "The CLI stopped before returning a reply.",
                    }
                },
            )


def create_app(data_dir: Path, assets: Path):
    @asynccontextmanager
    async def lifespan(app):
        data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = (data_dir / "worker.lock").open("a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            raise RuntimeError(
                "Another Vikram server is using this data directory."
            ) from None
        try:
            database = data_dir / "sessions.sqlite3"
            database.touch(mode=0o600, exist_ok=True)
            store = Store(database)
            app.state.store = store
            with store.db:
                store.db.execute(
                    "UPDATE turns SET status='failed',output='Server stopped during the run.' WHERE status='running'"
                )
            task = asyncio.create_task(worker(store))
            try:
                async with AsyncExitStack() as stack:
                    for agent in get_catalog().agents.values():
                        await stack.enter_async_context(agent)
                    yield
            finally:
                task.cancel()
                try:
                    with suppress(asyncio.CancelledError):
                        await task
                finally:
                    store.db.close()
        finally:
            lock.close()

    async def agents(_request):
        catalog = get_catalog()
        return JSONResponse(
            [
                catalog.specs[name].model_dump(exclude={"system_prompt"})
                for name in catalog.agents
            ]
        )

    async def skills(_request):
        library = await skill_library().load()
        return JSONResponse(
            [
                {"name": s.name, "description": s.description}
                for s in library.skills
                if s.model_invocable
            ]
        )

    async def ag_ui(request):
        name = request.path_params.get("agent", DEFAULT_AGENT)
        agent = get_catalog().agents.get(name)
        if agent is None:
            raise HTTPException(404, "Agent not found.")
        run_input = await read_body(request, AGUIAdapter.build_run_input)
        adapter = AGUIAdapter(agent, run_input, accept=request.headers.get("accept"))
        return adapter.streaming_response(
            adapter.run_stream(
                usage_limits=UsageLimits(request_limit=MODEL_REQUEST_LIMIT),
                timeout=RUN_TIMEOUT_SECONDS,
            )
        )

    async def sessions(request):
        store = request.app.state.store
        if request.method == "GET":
            return JSONResponse(store.sessions())
        form = await read_body(request, Session.model_validate_json)
        require_agent(form.agent)
        with store.db:
            sid = store.new_session(form.title, form.agent)
        return JSONResponse(store.detail(sid), status_code=201)

    async def session(request):
        store = request.app.state.store
        sid = request.path_params["sid"]
        if request.method == "POST":
            form = await read_body(request, Prompt.model_validate_json)
        try:
            detail = store.detail(sid)
        except KeyError:
            raise HTTPException(404, "Session not found.") from None
        if request.method == "POST":
            with store.db:
                store.enqueue(sid, str(form.key), form.prompt)
            detail = store.detail(sid)
        return JSONResponse(
            detail, status_code=202 if request.method == "POST" else 200
        )

    async def schedules(request):
        store = request.app.state.store
        if request.method == "GET":
            return JSONResponse(store.schedules())
        ident = request.path_params.get("ident")
        if request.method == "PATCH":
            form = await read_body(request, Enabled.model_validate_json)
        else:
            form = await read_body(request, Schedule.model_validate_json)
        row = store.db.execute(
            "SELECT * FROM schedules WHERE id=?", (ident,)
        ).fetchone()
        if ident and row is None:
            raise HTTPException(404, "Schedule not found.")
        if isinstance(form, Enabled):
            spec = Schedule.model_validate_json(row["spec"])
            enabled = form.enabled
        else:
            spec = form
            enabled = bool(row["enabled"]) if row else True
        require_agent(spec.agent)
        if spec.session_id:
            target = store.db.execute(
                "SELECT agent FROM sessions WHERE id=?", (spec.session_id,)
            ).fetchone()
            if not target or target["agent"] != spec.agent:
                raise HTTPException(
                    422, "Select a session belonging to the chosen agent."
                )
        upcoming = spec.next_run(datetime.now(UTC))
        if enabled and not upcoming:
            raise HTTPException(422, "Choose a future local time for this schedule.")
        ident = ident or uuid4().hex
        with store.db:
            store.db.execute(
                """INSERT INTO schedules VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                spec=excluded.spec,next_run=excluded.next_run,enabled=excluded.enabled""",
                (ident, spec.model_dump_json(), upcoming if enabled else None, enabled),
            )
        return JSONResponse({"id": ident})

    async def error(_request, exc):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    return Starlette(
        lifespan=lifespan,
        middleware=[
            Middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
        ],
        exception_handlers={HTTPException: error},
        routes=[
            Route("/api/agents", agents),
            Route("/api/ag-ui", ag_ui, methods=["POST"]),
            Route("/api/ag-ui/{agent}", ag_ui, methods=["POST"]),
            Route("/api/skills", skills),
            Route("/api/sessions", sessions, methods=["GET", "POST"]),
            Route("/api/sessions/{sid}", session, methods=["GET", "POST"]),
            Route("/api/schedules", schedules, methods=["GET", "POST"]),
            Route("/api/schedules/{ident}", schedules, methods=["PUT", "PATCH"]),
            Mount("/", app=StaticFiles(directory=assets, html=True)),
        ],
    )


def serve(port: int, data_dir: Path | None):
    assets = Path(__file__).with_name("static")
    if not (assets / "index.html").is_file():
        raise ValueError(
            "Build the web client in the checkout with 'npm --prefix web ci' and 'npm --prefix web run build' before starting or installing Vikram."
        )
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    app = create_app(data_dir or base / "vikram" / "web", assets)
    uvicorn.run(app, host="127.0.0.1", port=port, proxy_headers=False, access_log=False)
