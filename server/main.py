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
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import Connection, create_engine, event
from starlette.concurrency import run_in_threadpool

from . import (
    archive,
    assets,
    audit,
    catalog,
    device_listener,
    devices,
    family,
    find,
    identity,
    igdb,
    inbox,
    integrations,
    missing,
    policy,
    provision,
    saves,
    shelves,
    signatures,
    tokens,
    upgrade,
    wants,
)
from .accounts import Caller
from .library import recover, worker


class Credentials(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"^\S+$")
    password: str = Field(min_length=12, max_length=256)


class AppSignIn(Credentials):
    app: str = Field(default="App", min_length=1, max_length=60)


class NewPassword(BaseModel):
    current: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=12, max_length=256)


class Look(BaseModel):
    theme: Literal["harbor", "cartridge"]


def create() -> FastAPI:
    data = Path(os.getenv("DATA_DIR", "data")).resolve()
    root = Path(os.getenv("LIBRARY_DIR", "library")).absolute()
    archive_dir = Path(
        os.getenv("ARCHIVE_DIR") or root / ".retroharbor" / "archive"
    ).absolute()
    mapping: dict[str, str] = json.loads(os.getenv("PLATFORMS") or "{}")
    if not isinstance(mapping, dict) or not all(
        isinstance(v, str) and v.strip() for v in mapping.values()
    ):
        raise ValueError("PLATFORMS must map folders to non-empty platform names")
    public = os.getenv("PUBLIC_URL", "").rstrip("/")
    local = os.getenv("LOCAL_PORT", "8000")  # development on a second port
    origins = (
        [public]
        if public
        else [f"http://{h}:{local}" for h in ("localhost", "127.0.0.1")]
    )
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
        conn.create_function("fold", 1, catalog.fold, deterministic=True)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        data.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (data / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            cfg = upgrade.prepare(data)
            with db.begin() as c:
                c.exec_driver_sql("pragma journal_mode=wal")
                # Python only opens a transaction at the first write to a row, so
                # without this a failed update could leave some tables changed.
                c.exec_driver_sql("begin immediate")
                cfg.attributes["connection"] = c
                command.upgrade(cfg, "head")
                recover(c)
                provision.recover(c)
            key, cert = identity.ensure(data)
            state["fingerprint"] = identity.fingerprint(cert.read_bytes())
            stop = Event()
            thread = Thread(target=worker, args=(db, root, mapping, stop), daemon=True)
            thread.start()
            filing = Thread(target=box.worker, args=(stop, stock.run), daemon=True)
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
                lookups.stop.set()
                box.wake.set()
                thread.join()
                filing.join()
                lookups.close()
                db.dispose()

    state: dict[str, str] = {}
    lookups = igdb.Lookups()
    box = inbox.Inbox(db, root, lookups)
    stock = archive.Archive(db, root, archive_dir, box)
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.archive = stock  # so tests can run a pass without the worker
    api = APIRouter(prefix="/api/v1")
    hasher = PasswordHasher()
    guard = Lock()

    def digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def identify(req: Request) -> Caller:
        if tokens.presented(req):
            return tokens.authorize(db, req)
        with db.connect() as c:
            row = c.exec_driver_sql(
                "select person,coalesce(role,'admin') from sessions left join people on people.id=person where token=? and expires>unixepoch() and (person is null or active=1)",
                (digest(req.cookies.get("session", "")),),
            ).first()
        if not row:
            raise HTTPException(401, "Sign in again.")
        return Caller(row[0], row[1])

    def anyone(req: Request) -> None:
        """Any signed-in account. Routes narrow it down with the caller."""
        req.state.caller = identify(req)

    def admin(req: Request) -> None:
        anyone(req)
        if not req.state.caller.admin:
            raise HTTPException(403, "Administrator required")

    def member(req: Request) -> int:
        person = identify(req).person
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
                    # A page on another site cannot send this header, and a token
                    # never uses the session. Apps may carry a proxy's cookies.
                    # An app signs in the same way, with a password instead.
                    and not (
                        "origin" not in req.headers
                        and (
                            tokens.presented(req)
                            or req.url.path == "/api/v1/auth/token"
                        )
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
        if req.url.path.startswith("/assets/") and response.status_code in (200, 304):
            # The build names these files after their content.
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            # Pictures bring their own rule. Everything else is never kept.
            response.headers.setdefault("Cache-Control", "no-store")
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    # Async, so it answers even when every worker thread is waiting.
    @app.get("/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    @api.get("/session")
    def status(req: Request) -> dict[str, Any]:
        with db.connect() as c:
            setup = not bool(c.exec_driver_sql("select 1 from admin").first())
            theme = c.exec_driver_sql(
                "select value from settings where key='theme'"
            ).scalar()
            try:
                who = identify(req)
            except HTTPException:
                who = None
            person = (
                who
                and c.exec_driver_sql(
                    "select id,name from people where id=?", (who.person,)
                ).first()
            )
        role = who.role if who else None
        return {
            "setup": setup,
            "signed": bool(role),
            "role": role,
            "person": dict(person._mapping) if person else None,
            "theme": theme or "harbor",
        }

    def check(c: Connection, form: Credentials) -> tuple[int | None, str]:
        """The account for a username and password: its person ID and role."""
        if (
            c.exec_driver_sql(
                "select count(*) from audit where event='denied' and at>unixepoch()-60"
            ).scalar_one()
            >= 8
        ):
            raise HTTPException(429, "Wait one minute before trying again.")
        row = (
            c.exec_driver_sql(
                "select id,name,password,role from people where name=? and active=1",
                (form.name,),
            ).first()
            or c.exec_driver_sql(
                "select null id,name,password,'admin' role from admin"
            ).first()
        )
        if not row:
            raise HTTPException(409, "Set up the server first.")
        try:
            hasher.verify(row.password, form.password)
            if row.name.casefold() != form.name.casefold():
                raise VerifyMismatchError
        except VerifyMismatchError:
            c.exec_driver_sql("insert into audit(event) values('denied')")
            c.commit()
            raise HTTPException(401, "Check your username and password.") from None
        return row.id, row.role

    @api.post("/auth/token")
    def app_sign_in(form: AppSignIn) -> dict[str, Any]:
        """Sign an app in. Its token acts as this account until it signs out,
        goes unused for 90 days or is revoked."""
        with guard, db.begin() as c:
            person, role = check(c, form)
            _, secret = tokens.issue(c, form.app, person is None, person, login=True)
            c.exec_driver_sql(
                "insert into audit(event) values(?)",
                (f"app login {person or 'administrator'}",),
            )
            name = c.exec_driver_sql(
                "select name from people where id=? union all select name from admin where ? is null",
                (person, person),
            ).scalar_one()
        return {"token": secret, "role": role, "person": person, "name": name}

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
                person = check(c, form)[0]
            else:
                raise HTTPException(400, "Invalid action")
            token = secrets.token_urlsafe(32)
            c.exec_driver_sql("delete from sessions where expires<=unixepoch()")
            c.exec_driver_sql(
                "insert into sessions(token,expires,person) values(?,unixepoch()+43200,?)",
                (digest(token), person),
            )
            if action == "login":
                action = f"login {person or 'administrator'}"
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
    members = APIRouter(dependencies=[Depends(anyone)])

    @api.post("/logout")
    def logout(req: Request, response: Response) -> None:
        identify(req)
        if tokens.presented(req):
            tokens.sign_out(db, req)
            return
        with db.begin() as c:
            c.exec_driver_sql(
                "delete from sessions where token=?", (digest(req.cookies["session"]),)
            )
        response.delete_cookie("session")

    @members.post("/password")
    def change_password(req: Request, form: NewPassword) -> dict[str, bool]:
        """Change the caller's own password and sign them out everywhere else."""
        who = req.state.caller
        table, key = ("admin", 1) if who.admin else ("people", who.person)
        with guard, db.begin() as c:
            name = c.exec_driver_sql(
                f"select name from {table} where id=?", (key,)
            ).scalar_one()
            check(c, Credentials.model_construct(name=name, password=form.current))
            c.exec_driver_sql(
                f"update {table} set password=? where id=?",
                (hasher.hash(form.password), key),
            )
            keep = digest(
                tokens.sent(req)
                if tokens.presented(req)
                else req.cookies.get("session", "")
            )
            tokens.end_sign_ins(c, who.person, keep)
            c.exec_driver_sql(
                "insert into audit(event) values(?)",
                (f"password changed {who.person or 'administrator'}",),
            )
        return {"ok": True}

    @private.post("/scan", status_code=202)
    def enqueue() -> dict[str, int]:
        with db.begin() as c:
            c.exec_driver_sql("insert or ignore into jobs(state) values('queued')")
            return {
                "id": c.exec_driver_sql(
                    "select id from jobs where state in ('queued','running')"
                ).scalar_one()
            }

    catalog.register(private, members, db, public)
    shelves.register(members, db)
    missing.register(private, db, root)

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

    integrations.register(api, db, public)
    tokens.register(private, db)
    audit.register(private, db)
    policy.register(private, api, db)
    family.register(private, api, db, member, hasher)
    devices.register(private, members, api, db, root, public, device_port is not None)
    provision.register(private, db, device_files, device_port, device_url, state)
    assets.register(private, members, api, db, root)
    saves.register(private, api, db)
    igdb.register(private, db, lookups)
    find.register(members, db, root, box)
    wants.register(members, db)
    inbox.register(private, db, root, box, stock)
    api.include_router(private)
    api.include_router(members)
    app.include_router(api)
    if Path("web/dist").is_dir():
        app.mount("/", StaticFiles(directory="web/dist", html=True))
    return app


app = create()
