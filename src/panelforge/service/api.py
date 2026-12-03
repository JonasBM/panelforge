"""FastAPI service and server-rendered Arr-style WebUI."""

from __future__ import annotations

import base64
import json
import logging
import os
import secrets
import threading
import time
import zipfile
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask
from starlette.middleware.sessions import SessionMiddleware

from .. import __version__
from ..config import Settings
from ..doctor import run_doctor
from ..exporters.kfx import KFX_EXPORTER_VERSION
from . import editor as editor_service
from .auth import SESSION_COOKIE, AuthManager
from .db import Database
from .publication import read_manifest, reconcile_publications, safe_join
from .scanner import scan_once
from .settings import LibraryConfig, ServiceSettings
from .worker import start_worker_process

log = logging.getLogger("panelforge.api")
WEB_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"


@dataclass
class AppState:
    settings: ServiceSettings
    db: Database
    auth: AuthManager
    scan_now: threading.Event
    stop_event: threading.Event
    worker_proc: Any = None
    worker_stop: Any = None
    scanner_thread: threading.Thread | None = None
    last_scan: str | None = None


def _json_reasons(value: str | None) -> list[str]:
    try:
        data = json.loads(value or "[]")
        return [str(x) for x in data] if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def _book_public(book: dict[str, Any], settings: ServiceSettings) -> dict[str, Any]:
    out = dict(book)
    out["review_reasons"] = _json_reasons(book.get("review_reasons"))
    out["output_exists"] = False
    if book.get("output_relpath"):
        try:
            out["output_exists"] = safe_join(settings.output_dir, book["output_relpath"]).is_file()
        except ValueError:
            out["output_exists"] = False
    out["exporter_outdated"] = bool(
        book.get("exporter_version")
        and book.get("exporter_version") != KFX_EXPORTER_VERSION
    )
    out["preview_count"] = 0
    if book.get("metadata_relpath"):
        try:
            pdir = safe_join(settings.metadata_dir, book["metadata_relpath"]) / "previews"
            if pdir.is_dir():
                out["preview_count"] = len(list(pdir.glob("preview-*")))
        except ValueError:
            pass
    return out


def _auth_ok(request: Request, token: str) -> bool:
    if not token:
        return True
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(header.split(" ", 1)[1]).decode("utf-8")
        _user, _, password = decoded.partition(":")
    except Exception:
        return False
    return secrets.compare_digest(password, token)


def _session_user(request: Request) -> str | None:
    try:
        session = request.session
    except Exception:
        return None
    expires = float(session.get("exp", 0) or 0)
    if session.get("user") and expires >= time.time():
        return str(session["user"])
    if session:
        session.clear()
    return None


def _csrf_token(request: Request) -> str:
    try:
        return str(request.session.get("csrf", ""))
    except Exception:
        return ""


def _require_read(request: Request) -> None:
    if _session_user(request):
        return
    token = request.app.state.ctx.settings.auth_token
    if token and _auth_ok(request, token):
        return
    raise HTTPException(
        status_code=401,
        detail="authentication required",
        headers={"WWW-Authenticate": 'Basic realm="PanelForge"'},
    )


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    host = request.headers.get("host")
    try:
        from urllib.parse import urlparse

        return bool(host and urlparse(origin).netloc == host)
    except Exception:
        return False


async def _require_write(request: Request) -> None:
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="cross-origin write rejected")
    if _session_user(request):
        supplied = request.headers.get("x-csrf-token") or request.query_params.get("_csrf", "")
        if not supplied and request.headers.get("content-type", "").startswith(
            ("application/x-www-form-urlencoded", "multipart/form-data")
        ):
            form = await request.form()
            supplied = str(form.get("_csrf", ""))
        expected = _csrf_token(request)
        if not expected or not supplied or not secrets.compare_digest(str(supplied), expected):
            raise HTTPException(status_code=403, detail="CSRF token missing or invalid")
        return
    token = request.app.state.ctx.settings.auth_token
    if token and _auth_ok(request, token):
        return
    if request.app.state.ctx.auth.setup_required:
        raise HTTPException(status_code=403, detail="administrator setup is required")
    raise HTTPException(
        status_code=401,
        detail="authentication required",
        headers={"WWW-Authenticate": 'Basic realm="PanelForge"'},
    )


def create_app(
    settings: ServiceSettings | None = None,
    *,
    start_services: bool = False,
    config_dir: Path | str | None = None,
) -> FastAPI:
    if settings is None:
        settings = ServiceSettings.load(config_dir)
    settings.ensure_dirs()
    settings.save()
    auth = AuthManager(settings)
    auth.ensure_files()
    if auth.setup_required:
        log.warning(
            "administrator setup required; read the one-time setup token from %s",
            settings.config_dir / "setup-token",
        )
    db = Database(settings.db_path)
    db.migrate()
    db.sync_libraries(settings.libraries)
    ctx = AppState(
        settings=settings,
        db=db,
        auth=auth,
        scan_now=threading.Event(),
        stop_event=threading.Event(),
    )
    ctx.last_scan = db.get_state("last_scan")

    def scan_loop() -> None:
        while not ctx.stop_event.is_set():
            try:
                summary = scan_once(ctx.settings, db)
                ctx.last_scan = summary.started_at
            except Exception:
                log.exception("library scan failed")
            ctx.scan_now.wait(timeout=max(5, ctx.settings.scan_interval_seconds))
            ctx.scan_now.clear()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        for message in reconcile_publications(ctx.settings, db):
            log.info("reconcile: %s", message)
        db.recover_interrupted()
        if start_services:
            ctx.scanner_thread = threading.Thread(
                target=scan_loop, name="panelforge-scanner", daemon=True
            )
            ctx.scanner_thread.start()
            ctx.worker_proc, ctx.worker_stop = start_worker_process(str(ctx.settings.config_dir))
            log.info("worker process started pid=%s", ctx.worker_proc.pid)
        yield
        ctx.stop_event.set()
        ctx.scan_now.set()
        if ctx.scanner_thread and ctx.scanner_thread.is_alive():
            ctx.scanner_thread.join(timeout=10)
        if ctx.worker_stop is not None:
            ctx.worker_stop.set()
        if ctx.worker_proc is not None and ctx.worker_proc.is_alive():
            ctx.worker_proc.join(timeout=20)
            if ctx.worker_proc.is_alive():
                ctx.worker_proc.terminate()
                ctx.worker_proc.join(timeout=10)

    app = FastAPI(title="PanelForge", version=__version__, lifespan=lifespan)
    app.state.ctx = ctx
    app.add_middleware(
        SessionMiddleware,
        secret_key=auth.session_secret,
        session_cookie=SESSION_COOKIE,
        max_age=int(settings.session_hours * 3600),
        same_site="lax",
        https_only=bool(settings.secure_cookies),
    )
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

    def fmt_ts(value: Any) -> str:
        text = str(value or "")
        return text.replace("T", " ").replace("+00:00", " UTC")

    def filesize(value: Any) -> str:
        try:
            n = float(value or 0)
        except (TypeError, ValueError):
            return "?"
        for unit in ("B", "KiB", "MiB", "GiB"):
            if n < 1024 or unit == "GiB":
                return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
            n /= 1024
        return f"{n:.1f} GiB"

    templates.env.filters["fmt_ts"] = fmt_ts
    templates.env.filters["filesize"] = filesize
    templates.env.filters["basename"] = lambda v: Path(str(v)).name

    def _login_session(request: Request, username: str) -> None:
        request.session.clear()
        request.session["user"] = username
        request.session["csrf"] = secrets.token_urlsafe(32)
        request.session["exp"] = time.time() + int(settings.session_hours * 3600)

    def render(request: Request, name: str, active: str, **context: Any) -> HTMLResponse:
        session_user = _session_user(request)
        base = {
            "request": request,
            "settings": ctx.settings,
            "active": active,
            "version": __version__,
            "auth_required": bool(auth.admin_exists or auth.legacy_token or auth.setup_required),
            "session_user": session_user,
            "csrf_token": _csrf_token(request),
            "setup_required": auth.setup_required,
            "last_scan": ctx.last_scan,
            "msg": request.query_params.get("msg"),
            "writable": bool(session_user or auth.legacy_token),
        }
        base.update(context)
        return templates.TemplateResponse(request, name, base)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        if (
            exc.status_code == 401
            and not request.url.path.startswith("/api/")
            and not auth.legacy_token
        ):
            target = "/setup" if auth.setup_required else "/login"
            return RedirectResponse(target, status_code=303)
        return JSONResponse(
            {"detail": exc.detail}, status_code=exc.status_code,
            headers=exc.headers or None,
        )

    def book_or_404(book_id: int) -> dict[str, Any]:
        book = db.get_book(book_id)
        if book is None:
            raise HTTPException(404, "book not found")
        return book

    def job_or_404(job_id: int) -> dict[str, Any]:
        job = db.get_job(job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        return job

    def enqueue(book_id: int, action: str = "convert") -> int:
        book_or_404(book_id)
        try:
            job_id, _new = db.enqueue(
                book_id, action=action, max_attempts=ctx.settings.max_attempts,
                profile=ctx.settings.profile,
            )
            return job_id
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    # ---- authentication -------------------------------------------

    @app.get("/api/auth/status")
    def api_auth_status(request: Request) -> dict[str, Any]:
        user = _session_user(request)
        return {
            "setup_required": auth.setup_required,
            "admin_exists": auth.admin_exists,
            "legacy_token": bool(auth.legacy_token),
            "authenticated": bool(user or (auth.legacy_token and _auth_ok(request, auth.legacy_token))),
            "username": user or auth.username,
            "enforce_strong_passwords": auth.enforce_strong_passwords,
        }

    @app.get("/setup", response_class=HTMLResponse)
    def ui_setup(request: Request) -> HTMLResponse:
        if auth.admin_exists:
            return RedirectResponse("/login", status_code=303)
        if auth.legacy_token:
            return RedirectResponse("/", status_code=303)
        return render(
            request, "setup.html", "login",
            setup_token_path=str(ctx.settings.config_dir / "setup-token"),
            error=None,
        )

    @app.post("/setup", response_class=HTMLResponse)
    async def ui_setup_post(request: Request) -> HTMLResponse:
        if not auth.setup_required:
            return RedirectResponse("/login" if auth.admin_exists else "/", status_code=303)
        form = await request.form()
        username = str(form.get("username", "admin")).strip()
        password = str(form.get("password", ""))
        confirm = str(form.get("confirm", ""))
        enforce = (
            str(form.get("enforce_strong_passwords_present", "")) != "1"
            or form.get("enforce_strong_passwords") is not None
        )
        error = None
        if not auth.verify_setup_token(str(form.get("setup_token", ""))):
            error = "Invalid setup token. Read it from the setup-token file in /config."
        elif password != confirm:
            error = "Passwords do not match."
        else:
            try:
                auth.create_admin(
                    username, password, enforce_strong_passwords=enforce
                )
            except Exception as exc:
                error = str(exc)
            else:
                _login_session(request, auth.username or username)
                return RedirectResponse("/", status_code=303)
        return render(
            request, "setup.html", "login",
            setup_token_path=str(ctx.settings.config_dir / "setup-token"),
            error=error,
        )

    @app.get("/login", response_class=HTMLResponse)
    def ui_login(request: Request) -> HTMLResponse:
        if auth.setup_required:
            return RedirectResponse("/setup", status_code=303)
        if _session_user(request):
            return RedirectResponse("/", status_code=303)
        return render(
            request, "login.html", "login",
            error=None, legacy_only=bool(auth.legacy_token and not auth.admin_exists),
        )

    @app.post("/login", response_class=HTMLResponse)
    async def ui_login_post(request: Request) -> HTMLResponse:
        if auth.setup_required:
            return RedirectResponse("/setup", status_code=303)
        form = await request.form()
        username = str(form.get("username", ""))
        password = str(form.get("password", ""))
        if auth.verify_password(username, password):
            _login_session(request, auth.username or username)
            return RedirectResponse("/", status_code=303)
        return render(
            request, "login.html", "login",
            error="Invalid username or password.",
            legacy_only=bool(auth.legacy_token and not auth.admin_exists),
        )

    @app.post("/logout", dependencies=[Depends(_require_write)])
    def ui_logout(request: Request) -> RedirectResponse:
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    @app.get("/account/password", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_account(request: Request) -> HTMLResponse:
        return render(
            request, "account.html", "account",
            error=None, message=None, admin_exists=auth.admin_exists,
            enforce_strong_passwords=auth.enforce_strong_passwords,
            legacy_token=bool(auth.legacy_token),
        )

    @app.post("/account/password", response_class=HTMLResponse,
              dependencies=[Depends(_require_write)])
    async def ui_account_post(request: Request) -> HTMLResponse:
        form = await request.form()
        current = str(form.get("current", ""))
        new = str(form.get("new", ""))
        confirm = str(form.get("confirm", ""))
        error = None
        message = None
        if not auth.admin_exists:
            error = "No administrator password is configured; the legacy token is still active."
        elif new != confirm:
            error = "New passwords do not match."
        else:
            try:
                auth.change_password(current, new)
            except Exception as exc:
                error = str(exc)
            else:
                _login_session(request, auth.username or "")
                message = "Password changed. Other sessions remain valid until expiry."
        return render(
            request, "account.html", "account",
            error=error, message=message, admin_exists=auth.admin_exists,
            enforce_strong_passwords=auth.enforce_strong_passwords,
            legacy_token=bool(auth.legacy_token),
        )

    @app.get("/settings/security", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_security(request: Request) -> HTMLResponse:
        return render(
            request, "security.html", "settings",
            admin_exists=auth.admin_exists,
            enforce_strong_passwords=auth.enforce_strong_passwords,
            error=None,
        )

    @app.post("/ui/settings/security", response_class=HTMLResponse,
              dependencies=[Depends(_require_write)])
    async def ui_security_post(request: Request) -> HTMLResponse:
        form = await request.form()
        if not auth.admin_exists:
            return render(
                request, "security.html", "settings",
                admin_exists=False, enforce_strong_passwords=True,
                error="No administrator account exists.",
            )
        try:
            auth.set_password_policy(form.get("enforce_strong_passwords") is not None)
        except Exception as exc:
            return render(
                request, "security.html", "settings",
                admin_exists=True,
                enforce_strong_passwords=auth.enforce_strong_passwords,
                error=str(exc),
            )
        return RedirectResponse("/settings/security?msg=security+policy+saved", status_code=303)

    # ---- public ----------------------------------------------------

    @app.get("/health")
    def health() -> dict[str, Any]:
        worker_alive = bool(ctx.worker_proc is not None and ctx.worker_proc.is_alive())
        scanner_alive = bool(ctx.scanner_thread is not None and ctx.scanner_thread.is_alive())
        try:
            counts = db.overview_counts()
            db_ok = True
        except Exception:
            counts = {}
            db_ok = False
        return {
            "status": "ok" if db_ok else "degraded",
            "version": __version__,
            "database": db_ok,
            "worker_alive": worker_alive,
            "scanner_alive": scanner_alive,
            "services_started": start_services,
            "last_scan": ctx.last_scan,
            "counts": counts,
            "automation_enabled": ctx.settings.automation_enabled,
            "process": {"uid": os.getuid(), "gid": os.getgid()},
        }

    @app.get("/api/version")
    def version() -> dict[str, Any]:
        return {"name": "PanelForge", "version": __version__}

    # ---- JSON API --------------------------------------------------

    @app.get("/api/overview", dependencies=[Depends(_require_read)])
    def api_overview() -> dict[str, Any]:
        return {
            "counts": db.overview_counts(),
            "automation_enabled": ctx.settings.automation_enabled,
            "worker_paused": db.get_state("worker_paused") == "1",
            "last_scan": ctx.last_scan,
            "recent": db.events(limit=20),
        }

    @app.get("/api/libraries", dependencies=[Depends(_require_read)])
    def api_libraries() -> dict[str, Any]:
        return {"libraries": db.list_libraries()}

    @app.get("/api/books", dependencies=[Depends(_require_read)])
    def api_books(library: str | None = None, state: str | None = None,
                  review: bool | None = None, q: str | None = None,
                  series: str | None = None, limit: int = 100,
                  offset: int = 0) -> dict[str, Any]:
        books = db.list_books(library_id=library, job_state=state, review=review,
                              search=q, series=series, limit=min(limit, 500),
                              offset=offset)
        return {"books": [_book_public(b, ctx.settings) for b in books]}

    @app.get("/api/books/{book_id}", dependencies=[Depends(_require_read)])
    def api_book(book_id: int) -> dict[str, Any]:
        return _book_public(book_or_404(book_id), ctx.settings)

    @app.get("/api/books/{book_id}/panels", dependencies=[Depends(_require_read)])
    def api_panels(book_id: int) -> JSONResponse:
        book = book_or_404(book_id)
        if not book.get("metadata_relpath"):
            raise HTTPException(404, "no panel metadata")
        path = safe_join(ctx.settings.metadata_dir, book["metadata_relpath"]) / "panels.json"
        if not path.is_file():
            raise HTTPException(404, "panels.json missing")
        return JSONResponse(json.loads(path.read_text(encoding="utf-8")))

    @app.get("/api/books/{book_id}/download", dependencies=[Depends(_require_read)])
    def api_download(book_id: int) -> FileResponse:
        book = book_or_404(book_id)
        if not book.get("output_relpath"):
            raise HTTPException(404, "book has no output")
        path = safe_join(ctx.settings.output_dir, book["output_relpath"])
        if not path.is_file():
            raise HTTPException(404, "output file missing")
        return FileResponse(
            path, media_type="application/octet-stream", filename=path.name,
            headers={"X-Content-SHA256": book.get("output_sha256") or ""},
        )

    @app.get("/api/books/{book_id}/previews/{page}", dependencies=[Depends(_require_read)])
    def api_preview(book_id: int, page: int) -> FileResponse:
        book = book_or_404(book_id)
        if not book.get("metadata_relpath") or page < 1 or page > 100000:
            raise HTTPException(404, "preview not found")
        base = safe_join(ctx.settings.metadata_dir, book["metadata_relpath"]) / "previews"
        for suffix in (".jpg", ".png"):
            path = base / f"preview-p{page:04d}{suffix}"
            if path.is_file():
                return FileResponse(path, media_type="image/jpeg" if suffix == ".jpg"
                                    else "image/png")
        raise HTTPException(404, "preview not found")

    @app.get("/api/books/{book_id}/editor", dependencies=[Depends(_require_read)])
    def api_editor(book_id: int, page: int = 1) -> dict[str, Any]:
        book = book_or_404(book_id)
        try:
            return editor_service.editor_payload(ctx.settings, book, page)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/books/{book_id}/editor/page/{page}/image",
             dependencies=[Depends(_require_read)])
    def api_editor_image(book_id: int, page: int) -> Response:
        book = book_or_404(book_id)
        try:
            data, media = editor_service.page_image(ctx.settings, book, page)
        except Exception as exc:
            raise HTTPException(404, str(exc)) from exc
        return Response(content=data, media_type=media,
                        headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/books/{book_id}/editor/page/{page}",
              dependencies=[Depends(_require_write)])
    async def api_editor_save(book_id: int, page: int, request: Request) -> dict[str, Any]:
        book = book_or_404(book_id)
        payload = await request.json()
        try:
            result = editor_service.save_page_override(
                ctx.settings, book, page, payload
            )
        except Exception as exc:
            detail = str(exc)
            status = 409 if "concurrently" in detail else 400
            raise HTTPException(status, detail) from exc
        if payload.get("queue_export"):
            result["job_id"] = enqueue(book_id, "convert")
        return result

    @app.post("/api/books/{book_id}/editor/page/{page}/reset",
              dependencies=[Depends(_require_write)])
    async def api_editor_reset(book_id: int, page: int, request: Request) -> dict[str, Any]:
        book = book_or_404(book_id)
        payload = await request.json()
        try:
            result = editor_service.reset_page_override(
                ctx.settings, book, page, int(payload.get("revision", 0))
            )
        except Exception as exc:
            detail = str(exc)
            status = 409 if "concurrently" in detail else 400
            raise HTTPException(status, detail) from exc
        if payload.get("queue_export"):
            result["job_id"] = enqueue(book_id, "convert")
        return result

    @app.post("/api/books/{book_id}/editor/approve-book",
              dependencies=[Depends(_require_write)])
    async def api_editor_approve_book(book_id: int, request: Request) -> dict[str, Any]:
        book = book_or_404(book_id)
        payload = await request.json()
        if payload.get("confirm") is not True:
            raise HTTPException(400, "whole-book approval requires confirm=true")
        try:
            result = editor_service.approve_book(
                ctx.settings, book, int(payload.get("revision", 0))
            )
        except Exception as exc:
            detail = str(exc)
            status = 409 if "concurrently" in detail else 400
            raise HTTPException(status, detail) from exc
        if payload.get("queue_export"):
            result["job_id"] = enqueue(book_id, "convert")
        return result

    @app.post("/api/books/{book_id}/editor/build-candidates",
              dependencies=[Depends(_require_write)])
    def api_editor_build_candidates(book_id: int) -> dict[str, Any]:
        book = book_or_404(book_id)
        try:
            data = editor_service.build_candidates(
                ctx.settings, book, source_sha=str(book.get("source_sha256") or "")
            )
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"candidates": sorted((data.get("candidates") or {}).keys())}

    @app.post("/api/scan", dependencies=[Depends(_require_write)])
    def api_scan() -> dict[str, Any]:
        ctx.scan_now.set()
        return {"status": "accepted"}

    @app.post("/api/books/{book_id}/convert", dependencies=[Depends(_require_write)])
    def api_convert(book_id: int) -> dict[str, Any]:
        return {"job_id": enqueue(book_id, "convert")}

    @app.post("/api/books/{book_id}/redetect", dependencies=[Depends(_require_write)])
    def api_redetect(book_id: int) -> dict[str, Any]:
        return {"job_id": enqueue(book_id, "redetect")}

    @app.post("/api/queue/clear", dependencies=[Depends(_require_write)])
    def api_queue_clear() -> dict[str, Any]:
        return {"removed": db.clear_terminal_jobs()}

    @app.get("/api/queue", dependencies=[Depends(_require_read)])
    def api_queue() -> dict[str, Any]:
        return {
            "paused": db.get_state("worker_paused") == "1",
            "jobs": db.list_jobs(limit=200),
        }

    @app.post("/api/queue/pause", dependencies=[Depends(_require_write)])
    def api_pause(paused: bool = True) -> dict[str, Any]:
        db.set_state("worker_paused", "1" if paused else "0")
        return {"paused": paused}

    @app.post("/api/jobs/{job_id}/cancel", dependencies=[Depends(_require_write)])
    def api_cancel(job_id: int) -> dict[str, Any]:
        job_or_404(job_id)
        return {"state": db.cancel_job(job_id)}

    @app.post("/api/jobs/{job_id}/retry", dependencies=[Depends(_require_write)])
    def api_retry(job_id: int) -> dict[str, Any]:
        job_or_404(job_id)
        return {"job_id": db.retry_job(job_id)}

    @app.post("/api/jobs/{job_id}/priority", dependencies=[Depends(_require_write)])
    def api_priority(job_id: int, priority: int) -> dict[str, Any]:
        job_or_404(job_id)
        db.set_job_priority(job_id, priority)
        return {"job_id": job_id, "priority": priority}

    @app.get("/api/history", dependencies=[Depends(_require_read)])
    def api_history(limit: int = 100) -> dict[str, Any]:
        return {"events": db.events(limit=min(limit, 500)), "jobs": db.list_jobs(limit=200)}

    def doctor_report():
        return run_doctor(
            Settings(
                model_dir=ctx.settings.model_dir,
                inference_backend=ctx.settings.inference_backend,
                inference_device=ctx.settings.inference_device,
                allow_software_vulkan=ctx.settings.allow_software_vulkan,
                inference_fallback_cpu=ctx.settings.inference_fallback_cpu,
            )
        )

    @app.get("/api/system", dependencies=[Depends(_require_read)])
    def api_system() -> dict[str, Any]:
        report = doctor_report()
        return {
            "version": __version__,
            "doctor": report,
            "service": {
                "db": str(ctx.settings.db_path),
                "paths": {
                    "config": str(ctx.settings.config_dir),
                    "output": str(ctx.settings.output_dir),
                    "metadata": str(ctx.settings.metadata_dir),
                    "work": str(ctx.settings.work_dir),
                },
                "libraries": [lib.to_dict() for lib in ctx.settings.libraries],
                "worker_paused": db.get_state("worker_paused") == "1",
                "last_scan": ctx.last_scan,
            },
        }

    @app.get("/api/settings", dependencies=[Depends(_require_read)])
    def api_settings_get() -> dict[str, Any]:
        data = ctx.settings.to_dict()
        # Do not return the auth token to read clients.
        data["auth_token"] = "***" if data.get("auth_token") else ""
        return data

    @app.put("/api/settings", dependencies=[Depends(_require_write)])
    async def api_settings_put(request: Request) -> dict[str, Any]:
        payload = await request.json()
        updated = ctx.settings.to_dict()
        for key in ("scan_interval_seconds", "min_file_age_seconds", "stability_seconds",
                    "max_attempts", "work_retention_hours", "preview_max_width",
                    "automation_enabled", "review_policy", "log_level", "detector", "model_dir",
                    "inference_backend", "inference_device",
                    "allow_software_vulkan", "inference_fallback_cpu"):
            if key in payload:
                updated[key] = payload[key]
        if payload.get("libraries") is not None:
            libs = [LibraryConfig.from_dict(x) for x in payload["libraries"]]
            updated["libraries"] = [lib.to_dict() for lib in libs]
        confirm = bool(payload.get("confirm_full_library", False))
        old_auto = ctx.settings.automation_enabled
        candidate = ServiceSettings.from_dict(updated)
        enabling_auto = candidate.automation_enabled and not old_auto
        if enabling_auto and any(lib.automation == "auto" for lib in candidate.libraries) and not confirm:
            estimate = db.overview_counts()["eligible"]
            raise HTTPException(
                400,
                f"enabling full-library automation will queue approximately {estimate} "
                "books; resend with confirm_full_library=true",
            )
        now_ns = time.time_ns()
        for lib in candidate.libraries:
            old = next((x for x in ctx.settings.libraries if x.id == lib.id), None)
            if lib.automation == "new" and (old is None or old.automation != "new"
                                            or lib.automation_since_ns is None):
                lib.automation_since_ns = now_ns
        candidate.save()
        db.sync_libraries(candidate.libraries)
        ctx.settings = candidate
        app.state.ctx.settings = candidate
        return {"settings": api_settings_get()}

    @app.get("/api/download/zip", dependencies=[Depends(_require_read)])
    def api_zip(ids: Annotated[list[str] | None, Query()] = None) -> FileResponse:
        raw: list[str] = []
        for item in ids or []:
            raw.extend(item.split(","))
        try:
            book_ids = [int(x) for x in raw if x.strip()]
        except ValueError as exc:
            raise HTTPException(400, "ids must be integers") from exc
        if not book_ids or len(book_ids) > 100:
            raise HTTPException(400, "select between 1 and 100 books")
        tmp_dir = ctx.settings.work_dir / "downloads"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / f"panelforge-{secrets.token_hex(8)}.zip"
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as zf:
            for book_id in book_ids:
                book = book_or_404(book_id)
                if not book.get("output_relpath"):
                    continue
                path = safe_join(ctx.settings.output_dir, book["output_relpath"])
                if not path.is_file():
                    continue
                zf.write(path, book["output_relpath"])
        return FileResponse(
            tmp, media_type="application/zip", filename="panelforge-books.zip",
            background=BackgroundTask(lambda: tmp.unlink(missing_ok=True)),
        )

    # ---- WebUI -----------------------------------------------------

    @app.get("/", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_overview(request: Request) -> HTMLResponse:
        active = {
            "queued", "detecting", "exporting", "validating", "publishing"
        }
        recent_jobs = [j for j in db.list_jobs(limit=50) if j["state"] in active]
        return render(
            request, "overview.html", "overview",
            counts=db.overview_counts(), events=db.events(limit=15),
            active_jobs=recent_jobs,
            worker_paused=db.get_state("worker_paused") == "1",
        )

    @app.get("/library", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_library(request: Request, library: str | None = None, state: str | None = None,
                   review: bool | None = None, q: str | None = None,
                   series: str | None = None) -> HTMLResponse:
        show_series = not (series or q or state or review is not None)
        books = []
        if not show_series:
            books = [
                _book_public(b, ctx.settings)
                for b in db.list_books(library_id=library, job_state=state, review=review,
                                       search=q, series=series, limit=500)
            ]
        return render(
            request, "library.html", "library", books=books,
            series_rows=db.list_series(library) if show_series else [],
            show_series=show_series, series=series or "",
            libraries=db.list_libraries(), library=library or "", state=state or "",
            review_filter="" if review is None else ("1" if review else "0"), q=q or "",
        )

    @app.get("/books/{book_id}", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_book(request: Request, book_id: int) -> HTMLResponse:
        book = _book_public(book_or_404(book_id), ctx.settings)
        meta_dir = None
        manifest = None
        panels = None
        if book.get("metadata_relpath"):
            meta_dir = safe_join(ctx.settings.metadata_dir, book["metadata_relpath"])
            manifest = read_manifest(meta_dir)
            panels_path = meta_dir / "panels.json"
            if panels_path.is_file():
                try:
                    panels = json.loads(panels_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    panels = None
        job = db.active_job_for(book_id)
        return render(
            request, "book.html", "library", book=book, manifest=manifest,
            panel_data=panels, active_job=job, events=db.events(limit=30, book_id=book_id),
        )

    @app.get("/books/{book_id}/edit", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_editor(request: Request, book_id: int, page: int = 1) -> HTMLResponse:
        book = _book_public(book_or_404(book_id), ctx.settings)
        return render(
            request, "editor.html", "review", book=book, initial_page=max(1, page),
            writable=bool(ctx.settings.auth_token),
        )

    @app.get("/queue", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_queue(request: Request) -> HTMLResponse:
        return render(
            request, "queue.html", "queue", jobs=db.list_jobs(limit=300),
            paused=db.get_state("worker_paused") == "1", counts=db.overview_counts(),
        )

    @app.get("/review", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_review(request: Request) -> HTMLResponse:
        books = [
            _book_public(b, ctx.settings)
            for b in db.list_books(review=True, limit=500)
        ]
        return render(request, "review.html", "review", books=books)

    @app.get("/history", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_history(request: Request) -> HTMLResponse:
        return render(
            request, "history.html", "history", events=db.events(limit=200),
            jobs=db.list_jobs(limit=200),
        )

    @app.get("/settings", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_settings(request: Request) -> HTMLResponse:
        return render(
            request, "settings.html", "settings",
            libraries=db.list_libraries(), paused=db.get_state("worker_paused") == "1",
            counts=db.overview_counts(),
        )

    @app.get("/system", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_system(request: Request) -> HTMLResponse:
        return render(
            request, "system.html", "system", doctor=doctor_report(),
            counts=db.overview_counts(), paused=db.get_state("worker_paused") == "1",
        )

    # ---- UI actions ------------------------------------------------

    def redirect(request: Request, to: str, message: str) -> RedirectResponse:
        sep = "&" if "?" in to else "?"
        return RedirectResponse(f"{to}{sep}msg={message}", status_code=303)

    @app.post("/ui/scan", dependencies=[Depends(_require_write)])
    def ui_scan(request: Request) -> RedirectResponse:
        ctx.scan_now.set()
        return redirect(request, "/queue", "scan+requested")

    @app.post("/ui/books/{book_id}/convert", dependencies=[Depends(_require_write)])
    def ui_convert(request: Request, book_id: int) -> RedirectResponse:
        enqueue(book_id, "convert")
        return redirect(request, f"/books/{book_id}", "conversion+queued")

    @app.post("/ui/books/{book_id}/redetect", dependencies=[Depends(_require_write)])
    def ui_redetect(request: Request, book_id: int) -> RedirectResponse:
        enqueue(book_id, "redetect")
        return redirect(request, f"/books/{book_id}", "redetection+queued")

    @app.post("/ui/jobs/{job_id}/cancel", dependencies=[Depends(_require_write)])
    def ui_cancel(request: Request, job_id: int) -> RedirectResponse:
        job_or_404(job_id)
        db.cancel_job(job_id)
        return redirect(request, "/queue", "cancellation+requested")

    @app.post("/ui/jobs/{job_id}/retry", dependencies=[Depends(_require_write)])
    def ui_retry(request: Request, job_id: int) -> RedirectResponse:
        job_or_404(job_id)
        db.retry_job(job_id)
        return redirect(request, "/queue", "retry+queued")

    @app.post("/ui/jobs/{job_id}/priority", dependencies=[Depends(_require_write)])
    async def ui_priority(request: Request, job_id: int) -> RedirectResponse:
        job = job_or_404(job_id)
        form = await request.form()
        try:
            delta = int(str(form.get("delta", "0")))
        except ValueError:
            delta = 0
        db.set_job_priority(job_id, int(job.get("priority") or 0) + delta)
        return redirect(request, "/queue", "priority+updated")

    @app.post("/ui/queue/clear", dependencies=[Depends(_require_write)])
    def ui_queue_clear(request: Request) -> RedirectResponse:
        db.clear_terminal_jobs()
        return redirect(request, "/queue", "completed+jobs+cleared")

    @app.post("/ui/queue/pause", dependencies=[Depends(_require_write)])
    async def ui_pause(request: Request) -> RedirectResponse:
        form = await request.form()
        paused = "1" if str(form.get("paused", "0")) == "1" else "0"
        db.set_state("worker_paused", paused)
        return redirect(request, "/queue", "queue+updated")

    @app.post("/ui/settings", dependencies=[Depends(_require_write)])
    async def ui_settings_save(request: Request) -> RedirectResponse:
        form = await request.form()
        updated = ctx.settings.to_dict()
        updated["automation_enabled"] = str(form.get("automation_enabled", "")) == "on"
        policy = str(form.get("review_policy", ""))
        if policy in {"require", "warn", "full-page"}:
            updated["review_policy"] = policy
        try:
            updated["scan_interval_seconds"] = int(form.get("scan_interval_seconds", 900))
        except ValueError:
            pass
        libs = []
        for lib in ctx.settings.libraries:
            data = lib.to_dict()
            mode = form.get(f"automation_{lib.id}")
            if mode in {"manual", "new", "auto"}:
                data["automation"] = mode
            libs.append(data)
        updated["libraries"] = libs
        candidate = ServiceSettings.from_dict(updated)
        confirm = str(form.get("confirm_full_library", "")) == "on"
        if (candidate.automation_enabled and not ctx.settings.automation_enabled
                and any(lib.automation == "auto" for lib in candidate.libraries)
                and not confirm):
            return redirect(request, "/settings",
                            "full-library+automation+requires+confirmation")
        now_ns = time.time_ns()
        for lib in candidate.libraries:
            old = next((x for x in ctx.settings.libraries if x.id == lib.id), None)
            if lib.automation == "new" and (old is None or old.automation != "new"):
                lib.automation_since_ns = now_ns
        candidate.save()
        db.sync_libraries(candidate.libraries)
        ctx.settings = candidate
        app.state.ctx.settings = candidate
        return redirect(request, "/settings", "settings+saved")

    return app


def serve(config_dir: Path | str | None = None, host: str | None = None,
          port: int | None = None) -> None:
    import uvicorn

    settings = ServiceSettings.load(config_dir)
    app = create_app(settings, start_services=True)
    uvicorn.run(
        app, host=host or settings.host, port=port or settings.port,
        log_level=settings.log_level.lower(), proxy_headers=True,
        # Trust proxy headers only from the local proxy by default. Set
        # PANELFORGE_FORWARDED_ALLOW_IPS to the reverse-proxy address when it
        # runs in another container; never leave it open on a public interface.
        forwarded_allow_ips=os.environ.get("PANELFORGE_FORWARDED_ALLOW_IPS", "127.0.0.1"),
    )
