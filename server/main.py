import fcntl
import hashlib
import json
import os
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any, Literal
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
from starlette.concurrency import run_in_threadpool

from . import (
    assets,
    catalog,
    device_listener,
    devices,
    family,
    find,
    identity,
    igdb,
    inbox,
    integrations,
    policy,
    provision,
    saves,
    signatures,
)
from .library import recover, worker


class Credentials(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"^\S+$")
    password: str = Field(min_length=12, max_length=256)


class Collection(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    games: list[str] = Field(max_length=5000)


class CollectionEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    add: list[str] = Field(default_factory=list, max_length=5000)
    remove: list[str] = Field(default_factory=list, max_length=5000)


class Look(BaseModel):
    theme: Literal["harbor", "cartridge"]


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
    port_setting = os.getenv("DEVICE_PORT", "")
    if port_setting and not (port_setting.isdigit() and 0 < int(port_setting) < 65536):
        raise ValueError("DEVICE_PORT must be a TCP port number")
    device_port = int(port_setting) if port_setting else None
    device_files = Path(os.getenv("DEVICE_FILES", "device")).absolute()
    # Where handhelds reach the device port, when it differs from the address
    # the server uses to reach them, such as behind container port mapping.
    device_url = os.getenv("DEVICE_URL", "").rstrip("/") or None
    if device_url and (
        not device_url.startswith("https://")
        or not urlsplit(device_url).hostname
        or urlsplit(device_url).path
    ):
        raise ValueError("DEVICE_URL must be an HTTPS origin")
    db = create_engine(f"sqlite:///{data}/app.db", connect_args={"timeout": 15})

    @event.listens_for(db, "connect")
    def configure(conn: Any, _: Any) -> None:
        conn.execute("pragma foreign_keys=on")

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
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
                provision.recover(c)
            key, cert = identity.ensure(data)
            state["fingerprint"] = identity.fingerprint(cert.read_bytes())
            stop = Event()
            thread = Thread(target=worker, args=(db, root, mapping, stop), daemon=True)
            thread.start()
            filing = Thread(target=box.worker, args=(stop,), daemon=True)
            filing.start()
            listener = None
            try:
                if device_port:
                    listener = await device_listener.start(
                        application, device_port, key, cert
                    )
                yield
            finally:
                if listener:
                    listener[0].should_exit = True
                    await listener[1]
                stop.set()
                box.wake.set()
                thread.join()
                filing.join()
                db.dispose()

    state: dict[str, str] = {}
    box = inbox.Inbox(db, root)
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)
    api = APIRouter(prefix="/api/v1")
    hasher = PasswordHasher()
    guard = Lock()

    def digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def principal(req: Request) -> tuple[int | None, str]:
        with db.connect() as c:
            row = c.exec_driver_sql(
                "select person,coalesce(role,'admin') from sessions left join people on people.id=person where token=? and expires>unixepoch() and (person is null or active=1)",
                (digest(req.cookies.get("session", "")),),
            ).first()
            if not row:
                raise HTTPException(401, "Sign in again.")
            return row[0], row[1]

    def admin(req: Request) -> None:
        if principal(req)[0] is not None:
            raise HTTPException(403, "Administrator required")

    def member(req: Request) -> int:
        person, _ = principal(req)
        if person is None:
            raise HTTPException(403, "Player required")
        return person

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_: Request, error: RequestValidationError) -> JSONResponse:
        # Validation details can include passwords and raw request bodies.
        return JSONResponse(
            {"detail": "Check the required fields and length limits."}, 422
        )

    @app.middleware("http")
    async def sign(req: Request, call_next: Any) -> Response:
        """Check device signatures before any route runs. Protect runs first."""
        header = req.headers.get("authorization", "")
        if req.url.path.startswith("/api/v1/agent/") and header.startswith(
            "Signature "
        ):
            # A declared length bounds the body read below; chunked bodies are refused.
            default = "0" if req.method in ("GET", "HEAD") else ""
            length = req.headers.get("content-length", default)
            if not length.isdigit() or int(length) > signatures.BODY_LIMIT:
                return JSONResponse({"detail": "Send a smaller request"}, 413)
            body = await req.body()
            query = req.scope.get("query_string", b"").decode("latin-1")
            target = req.scope["raw_path"].decode("latin-1") + (
                "?" + query if query else ""
            )
            try:
                req.scope[signatures.VERIFIED] = await run_in_threadpool(
                    signatures.verify, db, header, req.method, target, body
                )
            except signatures.Rejected as rejected:
                return JSONResponse(
                    {"detail": rejected.reason},
                    401,
                    headers={"X-Server-Time": str(int(time.time()))},
                )
        response: Response = await call_next(req)
        return response

    @app.middleware("http")
    async def protect(req: Request, call_next: Any) -> Response:
        # The device listener admits only device routes and refuses browser headers.
        if (
            not req.scope.get(device_listener.DEVICE_SCOPE)
            and (req.url.path != "/health")
            and (
                req.headers.get("host") not in [urlsplit(o).netloc for o in origins]
                or (
                    req.method != "GET"
                    and not (
                        public
                        and req.url.path.startswith(
                            ("/api/v1/agent/", "/api/v1/integrations/")
                        )
                        and "origin" not in req.headers
                        and "cookie" not in req.headers
                    )
                    and (
                        req.headers.get("origin") not in origins
                        or req.headers.get("x-requested-with") != "web"
                    )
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
    def status(req: Request) -> dict[str, Any]:
        with db.connect() as c:
            setup = not bool(c.exec_driver_sql("select 1 from admin").first())
            theme = c.exec_driver_sql(
                "select value from settings where key='theme'"
            ).scalar()
        try:
            role = principal(req)[1]
        except HTTPException:
            role = None
        return {
            "setup": setup,
            "signed": bool(role),
            "role": role,
            "theme": theme or "harbor",
        }

    @api.post("/auth/{action}")
    def authenticate(
        action: str, form: Credentials, response: Response
    ) -> dict[str, bool]:
        with guard, db.begin() as c:
            row = c.exec_driver_sql("select * from admin").first()
            person = None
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
                account = c.exec_driver_sql(
                    "select id,name,password from people where name=? and active=1",
                    (form.name,),
                ).first()
                if account:
                    person = account.id
                    row = account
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
                "insert into sessions(token,expires,person) values(?,unixepoch()+43200,?)",
                (digest(token), person),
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

    @api.post("/logout")
    def logout(req: Request, response: Response) -> None:
        principal(req)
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

    catalog.register(private, db, public)

    @private.get("/identity")
    def server_identity() -> dict[str, Any]:
        """What provisioning gives a handheld so it can trust this server on the LAN."""
        return {"fingerprint": state["fingerprint"], "port": device_port}

    @private.post("/theme")
    def choose_theme(form: Look) -> dict[str, str]:
        """Set the household look, shown to everyone including the sign-in page."""
        with db.begin() as c:
            c.exec_driver_sql(
                "insert or replace into settings values('theme',?)", (form.theme,)
            )
            c.exec_driver_sql(
                "insert into audit(event) values(?)", (f"theme {form.theme}",)
            )
        return {"theme": form.theme}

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

    @private.post("/collections/{key}")
    def edit_collection(key: int, form: CollectionEdit) -> dict[str, int]:
        """Rename a collection or change its members, and resync devices using it."""
        try:
            with db.begin() as c:
                c.exec_driver_sql("begin immediate")
                if not c.exec_driver_sql(
                    "select 1 from collections where id=?", (key,)
                ).first():
                    raise HTTPException(404, "Unknown collection")
                if form.name:
                    c.exec_driver_sql(
                        "update collections set name=? where id=?", (form.name, key)
                    )
                for game in set(form.add):
                    c.exec_driver_sql(
                        "insert or ignore into members values (?,?)", (key, game)
                    )
                for game in set(form.remove):
                    c.exec_driver_sql(
                        "delete from members where collection=? and game=?",
                        (key, game),
                    )
                c.exec_driver_sql(
                    "insert into audit(event) values(?)",
                    (f"collection {key} edited",),
                )
                if form.add or form.remove:
                    for device in c.exec_driver_sql(
                        "select id from devices where collection=? and state='approved'",
                        (key,),
                    ).scalars():
                        try:
                            devices.assign_collection(c, device, key)
                        except HTTPException as exc:
                            reason = (
                                "Keep at least one game in it."
                                if exc.detail == "Choose a nonempty collection"
                                else exc.detail
                            )
                            raise HTTPException(
                                409, f"A handheld uses this collection. {reason}"
                            ) from None
                return {"id": key}
        except IntegrityError:
            raise HTTPException(409, "Choose a unique name and valid games.") from None

    integrations.register(api, db, public)
    policy.register(private, api, db)
    family.register(private, api, db, member, hasher)
    devices.register(private, api, db, root, public, device_port is not None)
    provision.register(private, db, device_files, device_port, device_url, state)
    assets.register(private, api, db, root)
    saves.register(private, api, db)
    igdb.register(private, db)
    find.register(private, db, root)
    inbox.register(private, db, root, box)
    api.include_router(private)
    app.include_router(api)
    if Path("web/dist").is_dir():
        app.mount("/", StaticFiles(directory="web/dist", html=True))
    return app


app = create()
