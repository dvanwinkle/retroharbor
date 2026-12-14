import fcntl
import hashlib
import json
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any
from urllib.parse import urlsplit

from alembic import command
from alembic.config import Config
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError

from .library import recover, worker


class Credentials(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"^\S+$")
    password: str = Field(min_length=12, max_length=256)


class Collection(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    games: list[str] = Field(max_length=5000)


def create() -> FastAPI:
    data = Path(os.getenv("DATA_DIR", "data")).resolve()
    root = Path(os.getenv("LIBRARY_DIR", "library")).absolute()
    mapping: dict[str, str] = json.loads(os.getenv("PLATFORMS") or "{}")
    if not isinstance(mapping, dict) or not all(
        isinstance(v, str) and v.strip() for v in mapping.values()
    ):
        raise ValueError("PLATFORMS must map folders to non-empty platform names")
    public = os.getenv("PUBLIC_URL", "").rstrip("/")
    origins = [public] if public else ["http://localhost:8000", "http://127.0.0.1:8000"]
    if public and (
        not public.startswith("https://")
        or not urlsplit(public).hostname
        or urlsplit(public).path
        or urlsplit(public).username is not None
        or urlsplit(public).query
        or urlsplit(public).fragment
    ):
        raise ValueError("PUBLIC_URL must be an HTTPS origin")
    db = create_engine(f"sqlite:///{data}/app.db", connect_args={"timeout": 15})

    @event.listens_for(db, "connect")
    def configure(conn: Any, _: Any) -> None:
        conn.execute("pragma foreign_keys=on")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        data.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (data / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with db.begin() as c:
                c.exec_driver_sql("pragma journal_mode=wal")
                cfg = Config()
                cfg.set_main_option(
                    "script_location", str(Path(__file__).parent / "migrations")
                )
                cfg.attributes["connection"] = c
                command.upgrade(cfg, "head")
                recover(c)
            stop = Event()
            thread = Thread(target=worker, args=(db, root, mapping, stop), daemon=True)
            thread.start()
            try:
                yield
            finally:
                stop.set()
                thread.join()
                db.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)
    api = APIRouter(prefix="/api/v1")
    hasher = PasswordHasher()
    guard = Lock()

    def digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def signed(req: Request) -> bool:
        with db.connect() as c:
            return bool(
                c.exec_driver_sql(
                    "select 1 from sessions where token=? and expires>unixepoch()",
                    (digest(req.cookies.get("session", "")),),
                ).first()
            )

    def admin(req: Request) -> None:
        if not signed(req):
            raise HTTPException(401, "Sign in again.")

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_: Request, error: RequestValidationError) -> JSONResponse:
        # Validation details can include passwords and raw request bodies.
        return JSONResponse(
            {"detail": "Check the required fields and length limits."}, 422
        )

    @app.middleware("http")
    async def protect(req: Request, call_next: Any) -> Response:
        if req.url.path != "/health" and (
            req.headers.get("host") not in [urlsplit(o).netloc for o in origins]
            or (
                req.method != "GET"
                and (
                    req.headers.get("origin") not in origins
                    or req.headers.get("x-requested-with") != "web"
                )
            )
        ):
            return JSONResponse({"detail": "Invalid origin"}, 403)
        response: Response = await call_next(req)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    @api.get("/session")
    def status(req: Request) -> dict[str, bool]:
        with db.connect() as c:
            setup = not bool(c.exec_driver_sql("select 1 from admin").first())
        return {"setup": setup, "signed": signed(req)}

    @api.post("/auth/{action}")
    def authenticate(
        action: str, form: Credentials, response: Response
    ) -> dict[str, bool]:
        with guard, db.begin() as c:
            row = c.exec_driver_sql("select * from admin").first()
            if action == "setup":
                if row or public:
                    raise HTTPException(
                        409,
                        "Complete setup on localhost before enabling remote access.",
                    )
                c.exec_driver_sql(
                    "insert into admin values(1,?,?)",
                    (form.name, hasher.hash(form.password)),
                )
            elif action == "login" and row:
                if (
                    c.exec_driver_sql(
                        "select count(*) from audit where event='denied' and at>unixepoch()-60"
                    ).scalar_one()
                    >= 8
                ):
                    raise HTTPException(429, "Wait one minute before trying again.")
                try:
                    hasher.verify(row.password, form.password)
                    if row.name != form.name:
                        raise VerifyMismatchError
                except VerifyMismatchError:
                    c.exec_driver_sql("insert into audit(event) values('denied')")
                    c.commit()
                    raise HTTPException(
                        401, "Check your username and password."
                    ) from None
            else:
                raise HTTPException(400, "Invalid action")
            token = secrets.token_urlsafe(32)
            c.exec_driver_sql("delete from sessions where expires<=unixepoch()")
            c.exec_driver_sql(
                "insert into sessions values(?,unixepoch()+43200)", (digest(token),)
            )
            c.exec_driver_sql("insert into audit(event) values(?)", (action,))
            response.set_cookie(
                "session",
                token,
                max_age=43200,
                secure=bool(public),
                httponly=True,
                samesite="strict",
            )
            return {"signed": True}

    private = APIRouter(dependencies=[Depends(admin)])

    @private.post("/logout")
    def logout(req: Request, response: Response) -> None:
        with db.begin() as c:
            c.exec_driver_sql(
                "delete from sessions where token=?", (digest(req.cookies["session"]),)
            )
        response.delete_cookie("session")

    @private.post("/scan", status_code=202)
    def enqueue() -> dict[str, int]:
        with db.begin() as c:
            c.exec_driver_sql("insert or ignore into jobs(state) values('queued')")
            return {
                "id": c.exec_driver_sql(
                    "select id from jobs where state in ('queued','running')"
                ).scalar_one()
            }

    @private.get("/library")
    def library() -> dict[str, Any]:
        with db.connect() as c:
            c.exec_driver_sql("begin")
            job = c.exec_driver_sql(
                "select * from jobs order by id desc limit 1"
            ).first()
            groups = [
                dict(r._mapping, games=[])
                for r in c.exec_driver_sql("select * from collections order by name")
            ]
            lookup = {g["id"]: g["games"] for g in groups}
            for row in c.exec_driver_sql("select * from members"):
                lookup[row.collection].append(row.game)
            games = [
                dict(r._mapping)
                for r in c.exec_driver_sql(
                    "select g.*,count(f.path) copies from games g left join files f on f.game=g.id and f.present=1 group by g.id order by title collate nocase"
                )
            ]
            return {
                "games": games,
                "collections": groups,
                "job": dict(job._mapping) if job else None,
            }

    @private.post("/collections", status_code=201)
    def collect(form: Collection) -> dict[str, int]:
        try:
            with db.begin() as c:
                key = c.exec_driver_sql(
                    "insert into collections(name) values(?) returning id", (form.name,)
                ).scalar_one()
                for game in set(form.games):
                    c.exec_driver_sql("insert into members values (?,?)", (key, game))
                c.exec_driver_sql(
                    "insert into audit(event) values('collection created')"
                )
                return {"id": key}
        except IntegrityError:
            raise HTTPException(409, "Choose a unique name and valid games.") from None

    api.include_router(private)
    app.include_router(api)
    if Path("web/dist").is_dir():
        app.mount("/", StaticFiles(directory="web/dist", html=True))
    return app


app = create()
