"""FastAPI service and server-rendered Arr-style WebUI."""

from __future__ import annotations

import hashlib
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
from urllib.parse import quote, urlencode

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask
from starlette.middleware.sessions import SessionMiddleware

from .. import __version__
from ..config import Settings
from ..detection.review import classify_review
from ..doctor import run_doctor
from ..exporters.kfx import KFX_EXPORTER_VERSION
from ..metadata.cache import MetadataCache
from ..metadata.providers.mangarr import MangarrClient
from . import cwa as cwa_service
from . import editor as editor_service
from .auth import SESSION_COOKIE, AuthManager
from .credentials import CredentialStore
from .db import Database
from .publication import read_manifest, reconcile_publications, safe_join
from .publications import (
    PublicationError,
    action_eligible,
    build_projection,
    filter_series_items,
    find_book_view,
    publication_sort_key,
    queue_publications,
    validate_book_queue,
)
from .publications import (
    build_current_plan as build_publication_plan,
)
from .scanner import scan_once
from .settings import LibraryConfig, ServiceSettings
from .worker import start_worker_process

log = logging.getLogger("panelforge.api")
WEB_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"


def _static_version() -> str:
    digest = hashlib.sha256()
    for name in ("style.css", "ui.js", "editor.js", "favicon.png", "panelforge-icon.png"):
        path = STATIC_DIR / name
        if path.is_file():
            digest.update(name.encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


ASSET_VERSION = _static_version()


class _DynamicSessionMiddleware(SessionMiddleware):
    """Session middleware whose cookie policy follows saved settings.

    Session lifetime and the Secure flag are application settings, so changing
    them in the WebUI must take effect without rebuilding the ASGI app.
    """

    _BASE_FLAGS = "httponly; samesite=lax"

    async def __call__(self, scope, receive, send):
        if scope["type"] in {"http", "websocket"}:
            try:
                current = scope["app"].state.ctx.settings
                self.max_age = max(1, int(current.session_hours * 3600))
                self.security_flags = self._BASE_FLAGS + (
                    "; secure" if current.secure_cookies else ""
                )
            except (AttributeError, KeyError, TypeError):
                pass
        await super().__call__(scope, receive, send)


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
    cwa_thread: threading.Thread | None = None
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
    out["review_severity"] = (
        "review" if out.get("review_required")
        else "advisory" if out["review_reasons"]
        else "none"
    )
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


def _framing_status(settings: ServiceSettings, book: dict[str, Any]) -> dict[str, Any]:
    """Read the framing policy used for the last export, if recorded."""
    status: dict[str, Any] = {
        "policy": None,
        "recorded": False,
        "outdated": False,
        "current_policy": settings.framing,
    }
    relpath = book.get("metadata_relpath")
    if not relpath:
        return status
    try:
        report_path = safe_join(settings.metadata_dir, relpath) / "report.json"
    except ValueError:
        return status
    if not report_path.is_file():
        return status
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return status
    framing = report.get("framing") if isinstance(report, dict) else None
    if not isinstance(framing, dict):
        return status
    policy = framing.get("policy")
    if policy not in {"adaptive", "legacy"}:
        return status
    status.update(
        {
            "policy": policy,
            "recorded": True,
            "outdated": policy != settings.framing,
        }
    )
    return status


def _page_review_severity(page: dict[str, Any]) -> str:
    review = page.get("review") if isinstance(page, dict) else None
    reasons = review.get("reasons", []) if isinstance(review, dict) else []
    return classify_review(reasons, has_panels=bool(page.get("panels")))


def _enrich_panel_pages(panel_data: dict[str, Any] | None) -> None:
    if not panel_data:
        return
    for page in panel_data.get("pages", []) or []:
        review = page.setdefault("review", {})
        severity = _page_review_severity(page)
        review["severity"] = severity
        review["required"] = severity == "review"


def _session_user(request: Request) -> str | None:
    try:
        session = request.session
    except Exception:
        return None
    expires = float(session.get("exp", 0) or 0)
    if session.get("user") and expires >= time.time():
        try:
            expected = request.app.state.ctx.auth.session_epoch
            actual = int(session["epoch"])
        except (AttributeError, KeyError, TypeError, ValueError):
            expected = actual = None
        if expected is not None and actual == expected:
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
    raise HTTPException(status_code=401, detail="authentication required")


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
    if request.app.state.ctx.auth.setup_required:
        raise HTTPException(status_code=403, detail="administrator setup is required")
    raise HTTPException(status_code=401, detail="authentication required")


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
            "administrator setup required; open the WebUI to create the "
            "administrator account"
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

    def cwa_loop() -> None:
        while not ctx.stop_event.is_set():
            try:
                for message in cwa_service.reconcile(ctx.settings, db):
                    log.info("cwa: %s", message)
            except Exception:
                log.exception("CWA reconciliation failed")
            ctx.stop_event.wait(timeout=15)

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
            ctx.cwa_thread = threading.Thread(
                target=cwa_loop, name="panelforge-cwa", daemon=True
            )
            ctx.cwa_thread.start()
        yield
        ctx.stop_event.set()
        ctx.scan_now.set()
        if ctx.scanner_thread and ctx.scanner_thread.is_alive():
            ctx.scanner_thread.join(timeout=10)
        if ctx.cwa_thread and ctx.cwa_thread.is_alive():
            ctx.cwa_thread.join(timeout=5)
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
        _DynamicSessionMiddleware,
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
        request.session["exp"] = time.time() + int(
            ctx.settings.session_hours * 3600
        )
        request.session["epoch"] = auth.session_epoch

    def render(request: Request, name: str, active: str,
               status_code: int = 200, **context: Any) -> HTMLResponse:
        session_user = _session_user(request)
        base = {
            "request": request,
            "settings": ctx.settings,
            "active": active,
            "version": __version__,
            "asset_version": ASSET_VERSION,
            "auth_required": bool(auth.admin_exists or auth.setup_required),
            "session_user": session_user,
            "csrf_token": _csrf_token(request),
            "setup_required": auth.setup_required,
            "last_scan": ctx.last_scan,
            "msg": request.query_params.get("msg"),
            "writable": bool(session_user),
        }
        base.update(context)
        return templates.TemplateResponse(request, name, base, status_code=status_code)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        if not request.url.path.startswith("/api/"):
            if exc.status_code == 401:
                target = "/setup" if auth.setup_required else "/login"
                return RedirectResponse(target, status_code=303)
            if exc.status_code == 404:
                return render(
                    request, "error.html", "error", status_code=404,
                    error_title="Not found", error_message=str(exc.detail),
                )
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
        book = book_or_404(book_id)
        try:
            validate_book_queue(ctx.settings, db, book, action=action)
            job_id, _new = db.enqueue(
                book_id, action=action, max_attempts=ctx.settings.max_attempts,
                profile=ctx.settings.profile,
            )
            return job_id
        except PublicationError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    def zip_response(book_ids: list[int]) -> FileResponse:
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

    def page_url(path: str, params: dict[str, Any], page: int) -> str:
        values = {key: value for key, value in params.items()
                  if value not in {None, "", "all"} and key != "page"}
        values["page"] = page
        return f"{path}?{urlencode(values, doseq=True)}"

    def series_url(library_id: str, series: str) -> str:
        return f"/library/series/{quote(library_id, safe='')}/{quote(series, safe='')}"

    # ---- authentication -------------------------------------------

    @app.get("/api/auth/status")
    def api_auth_status(request: Request) -> dict[str, Any]:
        user = _session_user(request)
        return {
            "setup_required": auth.setup_required,
            "admin_exists": auth.admin_exists,
            "authenticated": bool(user),
            "username": user or auth.username,
            "enforce_strong_passwords": auth.enforce_strong_passwords,
        }

    @app.get("/setup", response_class=HTMLResponse)
    def ui_setup(request: Request) -> HTMLResponse:
        if auth.admin_exists:
            return RedirectResponse("/login", status_code=303)
        return render(request, "setup.html", "login", error=None)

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
        if password != confirm:
            error = "Passwords do not match."
        else:
            try:
                auth.create_admin(
                    username, password, enforce_strong_passwords=enforce
                )
            except Exception as exc:
                # Concurrent first-run requests race on the atomic auth.json
                # creation. The loser must never show a second registration.
                if auth.admin_exists:
                    return RedirectResponse("/login", status_code=303)
                error = str(exc)
            else:
                _login_session(request, auth.username or username)
                return RedirectResponse("/", status_code=303)
        return render(request, "setup.html", "login", error=error)

    @app.get("/login", response_class=HTMLResponse)
    def ui_login(request: Request) -> HTMLResponse:
        if auth.setup_required:
            return RedirectResponse("/setup", status_code=303)
        if _session_user(request):
            return RedirectResponse("/", status_code=303)
        return render(request, "login.html", "login", error=None)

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
            error = "No administrator account is configured."
        elif new != confirm:
            error = "New passwords do not match."
        else:
            try:
                auth.change_password(current, new)
            except Exception as exc:
                error = str(exc)
            else:
                _login_session(request, auth.username or "")
                message = "Password changed. Other sessions have been signed out."
        return render(
            request, "account.html", "account",
            error=error, message=message, admin_exists=auth.admin_exists,
            enforce_strong_passwords=auth.enforce_strong_passwords,
        )

    @app.get("/settings/security", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_security(request: Request) -> HTMLResponse:
        return render(
            request, "security.html", "settings",
            admin_exists=auth.admin_exists,
            enforce_strong_passwords=auth.enforce_strong_passwords,
            session_hours=ctx.settings.session_hours,
            secure_cookies=ctx.settings.secure_cookies,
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
                session_hours=ctx.settings.session_hours,
                secure_cookies=ctx.settings.secure_cookies,
                error="No administrator account exists.",
            )
        updated = ctx.settings.to_dict()
        try:
            updated["session_hours"] = int(
                form.get("session_hours", ctx.settings.session_hours)
            )
            updated["secure_cookies"] = form.get("secure_cookies") is not None
            candidate = ServiceSettings.from_dict(updated)
            candidate.metadata.mangarr_api_key = ctx.settings.metadata.mangarr_api_key
            candidate.save()
        except Exception as exc:
            return render(
                request, "security.html", "settings",
                admin_exists=True,
                enforce_strong_passwords=auth.enforce_strong_passwords,
                session_hours=ctx.settings.session_hours,
                secure_cookies=ctx.settings.secure_cookies,
                error=str(exc),
            )
        try:
            auth.set_password_policy(form.get("enforce_strong_passwords") is not None)
        except Exception as exc:
            return render(
                request, "security.html", "settings",
                admin_exists=True,
                enforce_strong_passwords=auth.enforce_strong_passwords,
                session_hours=candidate.session_hours,
                secure_cookies=candidate.secure_cookies,
                error=str(exc),
            )
        ctx.settings = candidate
        app.state.ctx.settings = candidate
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
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        books = db.list_books(library_id=library, job_state=state, review=review,
                              search=q, series=series, limit=limit, offset=offset)
        return {
            "books": [_book_public(b, ctx.settings) for b in books],
            "total": db.count_books(library_id=library, job_state=state,
                                    review=review, search=q, series=series),
            "limit": limit, "offset": offset,
        }

    @app.get("/api/books/{book_id}", dependencies=[Depends(_require_read)])
    def api_book(book_id: int) -> dict[str, Any]:
        book = book_or_404(book_id)
        out = _book_public(book, ctx.settings)
        out["framing"] = _framing_status(ctx.settings, book)
        out["review_policy"] = db.get_book_review_policy(book_id)
        out["effective_review_policy"] = db.effective_review_policy(
            book, ctx.settings.review_policy
        )
        return out

    @app.post("/api/books/reexport", dependencies=[Depends(_require_write)])
    async def api_books_reexport(request: Request) -> dict[str, Any]:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict) or not bool(payload.get("confirm")):
            raise HTTPException(
                400,
                "bulk re-export requires confirm=true; cached detection is "
                "reused and no inference is run",
            )
        candidates = db.list_reexport_candidates()
        projection = build_projection(ctx.settings, db, refresh=True)
        selected = []
        failed: list[dict[str, str]] = []
        for book in candidates:
            item = find_book_view(projection, int(book["id"]))
            if item is None:
                failed.append({"book": str(book.get("relative_path")),
                               "error": "not part of a publication"})
                continue
            selected.append(item["logical_id"])
        queued = already_active = 0
        if selected:
            try:
                result = queue_publications(
                    ctx.settings, db, selected, allow_existing=True,
                    projection=projection,
                )
                queued = int(result["queued"])
                already_active = int(result["already_active"])
            except PublicationError as exc:
                failed.append({"book": "selection", "error": str(exc)})
        return {
            "candidates": len(candidates),
            "queued": queued,
            "already_active": already_active,
            "failed": failed,
            "framing": ctx.settings.framing,
            "forced_redetection": False,
        }

    @app.put("/api/books/{book_id}/review-policy", dependencies=[Depends(_require_write)])
    async def api_book_review_policy(book_id: int, request: Request) -> dict[str, Any]:
        book_or_404(book_id)
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        policy = payload.get("policy") if isinstance(payload, dict) else None
        if policy in {"", "inherit", None}:
            db.set_book_review_policy(book_id, None)
        elif policy in {"require", "warn", "full-page"}:
            db.set_book_review_policy(book_id, str(policy))
        else:
            raise HTTPException(400, "policy must be inherit, require, warn or full-page")
        book = db.get_book(book_id)
        return {
            "book_id": book_id,
            "policy": db.get_book_review_policy(book_id),
            "effective": db.effective_review_policy(book, ctx.settings.review_policy),
        }

    @app.put("/api/series/review-policy", dependencies=[Depends(_require_write)])
    async def api_series_review_policy(request: Request) -> dict[str, Any]:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            raise HTTPException(400, "JSON object required")
        library_id = str(payload.get("library_id") or "")
        series = str(payload.get("series") or "")
        policy = payload.get("policy")
        if not library_id or not series:
            raise HTTPException(400, "library_id and series are required")
        if policy in {"", "inherit", None}:
            db.set_series_review_policy(library_id, series, None)
        elif policy in {"require", "warn", "full-page"}:
            db.set_series_review_policy(library_id, series, str(policy))
        else:
            raise HTTPException(400, "policy must be inherit, require, warn or full-page")
        return {"library_id": library_id, "series": series,
                "policy": (db.get_series_setting(library_id, series) or {}).get("review_policy")}

    @app.put("/api/series/alias", dependencies=[Depends(_require_write)])
    async def api_series_alias(request: Request) -> dict[str, Any]:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            raise HTTPException(400, "JSON object required")
        library_id = str(payload.get("library_id") or "")
        alias = str(payload.get("alias") or "").strip()
        canonical = str(payload.get("canonical") or "").strip() or None
        if not library_id or not alias:
            raise HTTPException(400, "library_id and alias are required")
        db.set_series_alias(library_id, alias, canonical)
        return {"library_id": library_id, "alias": alias, "canonical": canonical}

    @app.get("/api/books/{book_id}/metadata", dependencies=[Depends(_require_read)])
    def api_book_metadata(book_id: int) -> dict[str, Any]:
        book = book_or_404(book_id)
        data = db.get_book_metadata(book_id) or {}
        meta_dir = None
        if book.get("metadata_relpath"):
            try:
                meta_dir = safe_join(ctx.settings.metadata_dir, book["metadata_relpath"])
            except ValueError:
                meta_dir = None
        data["artifacts"] = {
            "metadata_json": bool(meta_dir and (meta_dir / "metadata.json").is_file()),
            "comicinfo": bool(meta_dir and (meta_dir / "ComicInfo.xml").is_file()),
            "opf": bool(book.get("output_relpath") and safe_join(
                ctx.settings.output_dir, str(Path(book["output_relpath"]).with_suffix(".opf"))
            ).is_file()),
            "cover": bool(book.get("output_relpath") and any(
                safe_join(
                    ctx.settings.output_dir,
                    str(Path(book["output_relpath"]).with_name(
                        Path(book["output_relpath"]).stem + f".cover.{ext}"
                    )),
                ).is_file()
                for ext in ("jpg", "jpeg", "png", "gif")
            )),
        }
        return data

    @app.get("/api/books/{book_id}/panels", dependencies=[Depends(_require_read)])
    def api_panels(book_id: int) -> JSONResponse:
        book = book_or_404(book_id)
        if not book.get("metadata_relpath"):
            raise HTTPException(404, "no panel metadata")
        path = safe_join(ctx.settings.metadata_dir, book["metadata_relpath"]) / "panels.json"
        if not path.is_file():
            raise HTTPException(404, "panels.json missing")
        return JSONResponse(json.loads(path.read_text(encoding="utf-8")))

    @app.get("/api/books/{book_id}/audit", dependencies=[Depends(_require_read)])
    def api_audit_archive(book_id: int) -> FileResponse:
        book = book_or_404(book_id)
        if not book.get("metadata_relpath"):
            raise HTTPException(404, "no metadata for audit archive")
        meta_dir = safe_join(ctx.settings.metadata_dir, book["metadata_relpath"])
        if not meta_dir.is_dir():
            raise HTTPException(404, "metadata directory missing")
        tmp_dir = ctx.settings.work_dir / "downloads"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(book["relative_path"]).stem
        tmp = tmp_dir / f"panelforge-audit-{secrets.token_hex(8)}.zip"
        allowed = (
            "panels.json", "report.json", "manifest.json", "overrides.json",
            "candidates.json", "diagnostics.json", "validation.json",
            "conversion-report.json", "metadata.json", "ComicInfo.xml",
        )
        with zipfile.ZipFile(tmp, "w") as zf:
            for name in allowed:
                path = meta_dir / name
                if path.is_file():
                    zf.write(path, f"metadata/{name}")
            sidecar_dir = meta_dir / "sidecars"
            if sidecar_dir.is_dir():
                for path in sorted(sidecar_dir.iterdir()):
                    if path.is_file():
                        zf.write(path, f"sidecars/{path.name}")
            preview_dir = meta_dir / "previews"
            if preview_dir.is_dir():
                for path in sorted(preview_dir.glob("preview-*")):
                    if path.is_file():
                        zf.write(path, f"previews/{path.name}")
            if book.get("output_relpath"):
                try:
                    candidate = safe_join(ctx.settings.output_dir, book["output_relpath"])
                except ValueError:
                    candidate = None
                if candidate is not None and candidate.is_file():
                    zf.write(
                        candidate, f"kfx/{candidate.name}",
                        compress_type=zipfile.ZIP_STORED,
                    )
            readme = (
                "PanelForge audit archive\n"
                f"book_id: {book_id}\n"
                f"relative_path: {book.get('relative_path')}\n"
                f"source_sha256: {book.get('source_sha256')}\n"
                f"detector_version: {book.get('detector_version') or ''}\n"
                f"exporter_version: {book.get('exporter_version') or ''}\n"
                f"review_required: {bool(book.get('review_required'))}\n"
                f"review_reasons: {book.get('review_reasons') or '[]'}\n"
                "\nContents are metadata, previews and the generated KFX. "
                "The source CBZ is deliberately not included.\n"
            )
            zf.writestr("README.txt", readme)
        return FileResponse(
            tmp, media_type="application/zip", filename=f"{stem}-audit.zip",
            background=BackgroundTask(lambda: tmp.unlink(missing_ok=True)),
        )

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

    @app.get("/api/books/{book_id}/cover", dependencies=[Depends(_require_read)])
    def api_cover(book_id: int) -> FileResponse:
        book = book_or_404(book_id)
        if not book.get("output_relpath"):
            raise HTTPException(404, "cover not found")
        base = Path(str(book["output_relpath"]))
        for ext in ("jpg", "jpeg", "png", "gif", "webp"):
            candidate = safe_join(
                ctx.settings.output_dir,
                str(base.with_name(base.stem + f".cover.{ext}")),
            )
            if candidate.is_file():
                media = "image/jpeg" if ext in {"jpg", "jpeg"} else f"image/{ext}"
                return FileResponse(candidate, media_type=media)
        raise HTTPException(404, "cover not found")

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
        job = job_or_404(job_id)
        try:
            validate_book_queue(
                ctx.settings, db, book_or_404(int(job["book_id"])),
                action=str(job.get("action") or "convert"),
            )
        except PublicationError as exc:
            raise HTTPException(400, str(exc)) from exc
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
        return ctx.settings.to_dict()

    @app.put("/api/settings", dependencies=[Depends(_require_write)])
    async def api_settings_put(request: Request) -> dict[str, Any]:
        payload = await request.json()
        updated = ctx.settings.to_dict()
        for key in ("scan_interval_seconds", "min_file_age_seconds", "stability_seconds",
                    "max_attempts", "work_retention_hours", "preview_max_width",
                    "automation_enabled", "review_policy", "framing", "log_level", "detector",
                    "model_dir", "inference_backend", "inference_device", "metadata",
                    "allow_software_vulkan", "inference_fallback_cpu", "cwa",
                    "session_hours", "secure_cookies"):
            if key in payload:
                updated[key] = payload[key]
        if payload.get("libraries") is not None:
            libs = [LibraryConfig.from_dict(x) for x in payload["libraries"]]
            updated["libraries"] = [lib.to_dict() for lib in libs]
        confirm = bool(payload.get("confirm_full_library", False))
        old_auto = ctx.settings.automation_enabled
        try:
            candidate = ServiceSettings.from_dict(updated)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc
        # The API cannot set the Mangarr credential. Keep it only while the
        # server URL is unchanged; a new server must be configured in the WebUI
        # with explicit intent.
        if candidate.metadata.mangarr_url != ctx.settings.metadata.mangarr_url:
            CredentialStore(ctx.settings.config_dir).set_mangarr_api_key("")
            candidate.metadata.mangarr_api_key = ""
        else:
            candidate.metadata.mangarr_api_key = ctx.settings.metadata.mangarr_api_key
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
        url_changed = candidate.metadata.mangarr_url != ctx.settings.metadata.mangarr_url
        candidate.save()
        db.sync_libraries(candidate.libraries)
        if url_changed:
            try:
                MetadataCache(candidate.metadata_cache_path).clear_provider("mangarr")
            except OSError:
                log.warning("could not invalidate Mangarr metadata cache")
            db.clear_series_links()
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
        projection = build_projection(ctx.settings, db, cache_only=True)
        counts = db.overview_counts()
        publications = projection.items
        cwa_counts = db.cwa_counts()
        active = {
            "queued", "detecting", "exporting", "validating", "publishing"
        }
        recent_jobs = db.list_jobs(states=tuple(active), limit=8)
        return render(
            request, "overview.html", "overview",
            counts=counts, events=db.events(limit=8),
            active_jobs=recent_jobs,
            worker_paused=db.get_state("worker_paused") == "1",
            publication_counts={
                "total": len(publications),
                "ready": sum(1 for item in publications if item["ready"]),
                "review": sum(
                    1 for item in publications
                    if item["statuses"]["review"]["status"] == "blocking"
                ),
                "published": sum(
                    1 for item in publications
                    if item["statuses"]["conversion"]["status"] == "published"
                ),
                "exceptions": sum(1 for item in publications if not item["ready"]),
            },
            cwa_counts=cwa_counts,
            cwa_status=cwa_service.status(ctx.settings, db),
        )

    @app.get("/library", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_library(request: Request, library: str | None = None,
                   state: str = "all", q: str | None = None,
                   sort: str = "series", page: int = 1,
                   per_page: int = 25, series: str | None = None) -> HTMLResponse:
        if series:
            library_id = library or (db.list_libraries()[0]["id"] if db.list_libraries() else "")
            return RedirectResponse(
                series_url(library_id, series), status_code=303
            )
        projection = build_projection(ctx.settings, db, cache_only=True)
        rows = list(projection.series_rows)
        total_before = len(rows)
        if library:
            rows = [row for row in rows if row["library_id"] == library]
        if q:
            needle = q.casefold()
            rows = [
                row for row in rows
                if needle in row["series"].casefold()
                or needle in row["library_id"].casefold()
            ]
        if state == "ready":
            rows = [row for row in rows if row["ready"]]
        elif state == "blocked":
            rows = [row for row in rows if row["blocked"]]
        elif state == "exceptions":
            rows = [row for row in rows if row["exceptions"]]
        elif state == "delivered":
            rows = [row for row in rows if row["delivered"]]
        elif state == "converted":
            rows = [row for row in rows if row["converted"]]
        elif state == "chapter_first":
            rows = [row for row in rows if row["mode"] == "chapter"]
        sort_keys = {
            "series", "publications", "ready", "blocked", "converted",
            "delivered", "mode",
        }
        sort = sort if sort in sort_keys else "series"
        if sort == "publications":
            rows.sort(key=lambda row: (-row["publications"], row["series"].casefold()))
        elif sort == "ready":
            rows.sort(key=lambda row: (-row["ready"], row["series"].casefold()))
        elif sort == "blocked":
            rows.sort(key=lambda row: (-row["blocked"], row["series"].casefold()))
        elif sort == "converted":
            rows.sort(key=lambda row: (-row["converted"], row["series"].casefold()))
        elif sort == "delivered":
            rows.sort(key=lambda row: (-row["delivered"], row["series"].casefold()))
        elif sort == "mode":
            rows.sort(key=lambda row: (row["mode"], row["series"].casefold()))
        else:
            rows.sort(key=lambda row: (row["series"].casefold(), row["library_id"]))
        per_page = max(5, min(per_page, 100))
        pages = max(1, (len(rows) + per_page - 1) // per_page)
        page = max(1, min(page, pages))
        offset = (page - 1) * per_page
        shown = rows[offset:offset + per_page]
        query = {"library": library, "state": state, "q": q, "sort": sort,
                 "per_page": per_page}
        sort_urls = {
            key: page_url("/library", {**query, "sort": key}, 1)
            for key in sort_keys
        }
        return render(
            request, "library.html", "library",
            series_rows=shown, total=len(rows), total_unfiltered=total_before,
            page=page, pages=pages, per_page=per_page,
            prev_url=page_url("/library", query, page - 1) if page > 1 else "",
            next_url=page_url("/library", query, page + 1) if page < pages else "",
            libraries=db.list_libraries(), library=library or "",
            state=state, q=q or "", sort=sort,
            sort_urls=sort_urls,
            current_url=str(request.url),
            cwa_counts=db.cwa_counts(),
            cwa_status=cwa_service.status(ctx.settings, db),
            publication_counts={
                "total": len(projection.items),
                "exceptions": sum(1 for item in projection.items if not item["ready"]),
                "review": sum(
                    1 for item in projection.items
                    if item["statuses"]["review"]["status"] == "blocking"
                ),
            },
        )

    @app.get("/library/series/{library_id}/{series_name:path}",
             response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_series(request: Request, library_id: str, series_name: str,
                  tab: str = "publications", state: str = "all",
                  q: str | None = None, sort: str = "volume", page: int = 1,
                  per_page: int = 25, return_to: str | None = None) -> HTMLResponse:
        projection = build_projection(ctx.settings, db, cache_only=True)
        canonical = db.resolve_series_alias(library_id, series_name) or series_name
        if canonical != series_name:
            return RedirectResponse(series_url(library_id, canonical), status_code=303)
        items = list(projection.series_items(library_id, canonical))
        unknown = [
            row for row in projection.unknown
            if str(row.get("series") or "") == canonical
            and (not row.get("source") or row.get("source", {}).get("library_id") in {None, library_id})
        ]
        if not items and not unknown:
            raise HTTPException(404, "series not found")
        publication_ids = {item["logical_id"] for item in items}
        all_suppressed = [
            row for row in projection.suppressed
            if row.get("logical_id") in publication_ids
            or (
                row.get("source")
                and str(row["source"].get("series") or "") == canonical
                and str(row["source"].get("library_id") or "") == library_id
            )
        ]
        if tab not in {"publications", "sources", "exceptions", "settings"}:
            tab = "publications"
        shown = filter_series_items(items, state=state, q=q)
        if sort == "title":
            shown.sort(key=lambda item: item["title"].casefold())
        elif sort == "state":
            shown.sort(key=lambda item: (
                not item["ready"],
                item["statuses"]["review"]["status"] != "blocking",
                item["title"].casefold(),
            ))
        else:
            shown.sort(key=publication_sort_key)
        per_page = max(5, min(per_page, 100))
        pages = max(1, (len(shown) + per_page - 1) // per_page)
        page = max(1, min(page, pages))
        offset = (page - 1) * per_page
        page_items = shown[offset:offset + per_page]

        source_rows: list[dict[str, Any]] = []
        seen_sources: set[tuple[int, str]] = set()
        suppression = {
            int(row["source"]["book_id"]): row for row in all_suppressed
            if row.get("source") and row["source"].get("book_id")
        }
        for item in items:
            for source in item["sources"]:
                book_id = int(source.get("book_id") or 0)
                if book_id in seen_sources:
                    continue
                seen_sources.add(book_id)
                source_rows.append({
                    "source": source,
                    "publication": item,
                    "role": "member",
                    "reason": (suppression.get(book_id) or {}).get("reason", ""),
                })
        for row in all_suppressed:
            source = row.get("source") or {}
            book_id = int(source.get("book_id") or 0)
            if not book_id or book_id in seen_sources:
                continue
            seen_sources.add(book_id)
            source_rows.append({
                "source": source,
                "publication": projection.by_id.get(str(row.get("logical_id") or "")),
                "role": "suppressed",
                "reason": str(row.get("reason") or ""),
            })
        for row in unknown:
            source = row.get("source") or {}
            book_id = int(source.get("book_id") or 0)
            if book_id and book_id not in seen_sources:
                seen_sources.add(book_id)
                source_rows.append({
                    "source": source, "publication": None,
                    "role": "unplanned", "reason": str(row.get("reason") or ""),
                })
        source_rows.sort(key=lambda row: str(row["source"].get("relative_path") or "").casefold())
        source_pages = max(1, (len(source_rows) + per_page - 1) // per_page)
        source_page = max(1, min(page, source_pages))
        source_shown = source_rows[(source_page - 1) * per_page:source_page * per_page]

        exceptions = [
            {
                "title": item["title"], "publication": item,
                "reasons": item["reasons"], "membership": item["status_label"],
                "sources": item["sources"],
            }
            for item in items if not item["ready"]
        ]
        exceptions.extend({
            "title": str(row.get("series") or canonical),
            "publication": None,
            "reasons": [str(row.get("reason") or "unplanned source")],
            "membership": "unplanned",
            "sources": [row.get("source")] if row.get("source") else [],
        } for row in unknown)
        exception_pages = max(1, (len(exceptions) + per_page - 1) // per_page)
        exception_page = max(1, min(page, exception_pages))
        exception_shown = exceptions[(exception_page - 1) * per_page:exception_page * per_page]

        setting = db.get_series_setting(library_id, canonical) or {}
        aliases = [
            row for row in db.list_series_aliases(library_id)
            if row.get("alias") == canonical or row.get("canonical") == canonical
        ]
        current_query = {"tab": "publications", "state": state, "q": q,
                         "sort": sort, "per_page": per_page}
        current_url = page_url(series_url(library_id, canonical), current_query, page)
        query = {"state": state, "q": q, "sort": sort, "per_page": per_page,
                 "return_to": return_to}
        return render(
            request, "series.html", "library",
            library_id=library_id, series=canonical, series_url=series_url,
            items=page_items, total=len(shown), all_items=items,
            page=page, pages=pages, per_page=per_page,
            prev_url=page_url(series_url(library_id, canonical), {**query, "tab": tab}, page - 1) if page > 1 else "",
            next_url=page_url(series_url(library_id, canonical), {**query, "tab": tab}, page + 1) if page < pages else "",
            tab=tab, state=state, q=q or "", sort=sort,
            return_to=safe_return(return_to, "/library"), current_url=current_url,
            filtered_total=len(shown), all_total=len(items),
            queueable_total=sum(1 for item in items if action_eligible(item, "queue")),
            reexportable_total=sum(1 for item in items if action_eligible(item, "reexport")),
            downloadable_total=sum(1 for item in items if action_eligible(item, "download")),
            filtered_queueable_total=sum(1 for item in shown if action_eligible(item, "queue")),
            filtered_reexportable_total=sum(1 for item in shown if action_eligible(item, "reexport")),
            filtered_downloadable_total=sum(1 for item in shown if action_eligible(item, "download")),
            source_rows=source_shown, source_total=len(source_rows),
            source_page=source_page, source_pages=source_pages,
            source_prev_url=page_url(series_url(library_id, canonical), {"tab": "sources", "per_page": per_page}, source_page - 1) if source_page > 1 else "",
            source_next_url=page_url(series_url(library_id, canonical), {"tab": "sources", "per_page": per_page}, source_page + 1) if source_page < source_pages else "",
            exceptions=exception_shown, exception_total=len(exceptions),
            exception_page=exception_page, exception_pages=exception_pages,
            exception_prev_url=page_url(series_url(library_id, canonical), {"tab": "exceptions", "per_page": per_page}, exception_page - 1) if exception_page > 1 else "",
            exception_next_url=page_url(series_url(library_id, canonical), {"tab": "exceptions", "per_page": per_page}, exception_page + 1) if exception_page < exception_pages else "",
            setting=setting, aliases=aliases,
            mode=db.get_series_publication_mode(library_id, canonical),
            review_policy=(setting.get("review_policy") or "inherit"),
            library=library_id,
            counts={
                "publications": len(items),
                "ready": sum(1 for item in items if item["ready"]),
                "blocking": sum(1 for item in items
                                if item["statuses"]["review"]["status"] == "blocking"),
                "exceptions": len(exceptions),
                "delivered": sum(1 for item in items
                                 if item["statuses"]["delivery"]["status"] == "confirmed"),
            },
        )

    def publication_page(request: Request, projection: Any, item: dict[str, Any],
                         *, tab: str = "summary", page: int = 1,
                         severity: str = "all", flagged: bool = False,
                         event_level: str | None = None,
                         return_to: str | None = None) -> HTMLResponse:
        if tab not in {"summary", "pages", "sources", "metadata", "activity"}:
            tab = "summary"
        book = item.get("book")
        book_id = item.get("book_id")
        panels = None
        rows: list[dict[str, Any]] = []
        if book_id and book and book.get("metadata_relpath"):
            meta_dir = safe_join(ctx.settings.metadata_dir, book["metadata_relpath"])
            panels_path = meta_dir / "panels.json"
            if panels_path.is_file():
                try:
                    panels = json.loads(panels_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    panels = None
                _enrich_panel_pages(panels)
        panel_count = 0
        review_counts = {"blocking": 0, "advisory": 0}
        if panels:
            for panel_page in panels.get("pages", []):
                panel_count += len(panel_page.get("panels", []) or [])
                review = panel_page.get("review") or {}
                page_severity = review.get("severity", "none")
                if severity != "all" and page_severity != severity:
                    continue
                if flagged and page_severity == "none":
                    continue
                if page_severity == "review":
                    review_counts["blocking"] += 1
                elif page_severity == "advisory":
                    review_counts["advisory"] += 1
                rows.append({
                    "index": panel_page.get("index", 0),
                    "number": int(panel_page.get("index", 0)) + 1,
                    "panels": len(panel_page.get("panels", [])),
                    "severity": page_severity,
                    "reasons": review.get("reasons", []) or [],
                })
        per_page = 25
        page_pages = max(1, (len(rows) + per_page - 1) // per_page)
        page = max(1, min(page, page_pages))
        page_rows = rows[(page - 1) * per_page:page * per_page]
        activity = []
        activity_total = 0
        activity_pages = 1
        activity_page = max(1, page)
        if book_id:
            activity_total = db.count_events(book_id=book_id, level=event_level)
            activity_pages = max(1, (activity_total + 24) // 25)
            activity_page = max(1, min(activity_page, activity_pages))
            activity = db.events(
                book_id=book_id, limit=25,
                offset=(activity_page - 1) * 25, level=event_level,
            )
        manifest = None
        if book_id and book and book.get("metadata_relpath"):
            try:
                manifest = read_manifest(safe_join(
                    ctx.settings.metadata_dir, book["metadata_relpath"]
                ))
            except (OSError, ValueError):
                manifest = None
        metadata = item.get("metadata") or {}
        fields = metadata.get("fields") or {}
        artifacts = {
            "metadata_json": False, "comicinfo": False, "opf": False, "cover": False,
        }
        if book_id and book and book.get("metadata_relpath"):
            try:
                meta_dir = safe_join(ctx.settings.metadata_dir, book["metadata_relpath"])
                artifacts["metadata_json"] = (meta_dir / "metadata.json").is_file()
                artifacts["comicinfo"] = (meta_dir / "ComicInfo.xml").is_file()
            except ValueError:
                pass
        if book_id and book and book.get("output_relpath"):
            base = safe_join(ctx.settings.output_dir, book["output_relpath"])
            artifacts["opf"] = base.with_suffix(".opf").is_file()
            artifacts["cover"] = any(
                base.with_name(base.stem + f".cover.{ext}").is_file()
                for ext in ("jpg", "jpeg", "png", "gif", "webp")
            )
        return render(
            request, "publication.html", "library",
            publication=item, tab=tab, page=page, pages=page_pages,
            return_to=safe_return(
                return_to,
                series_url(
                    str(item["sources"][0].get("library_id") or ""),
                    str(item["series"]),
                ) if item.get("sources") else "/library",
            ),
            current_url=str(request.url),
            page_rows=page_rows, page_total=len(rows), per_page=per_page,
            page_prev_url=page_url(
                f"/library/publications/{item['logical_id']}",
                {"tab": tab, "severity": severity, "flagged": "1" if flagged else "",
                 "return_to": return_to},
                page - 1,
            ) if page > 1 else "",
            page_next_url=page_url(
                f"/library/publications/{item['logical_id']}",
                {"tab": tab, "severity": severity, "flagged": "1" if flagged else "",
                 "return_to": return_to},
                page + 1,
            ) if page < page_pages else "",
            severity=severity, flagged=flagged,
            panel_count=panel_count, review_counts=review_counts,
            activity=activity, activity_total=activity_total,
            activity_page=activity_page, activity_pages=activity_pages,
            activity_prev_url=page_url(
                f"/library/publications/{item['logical_id']}",
                {"tab": "activity", "event_level": event_level,
                 "return_to": return_to},
                activity_page - 1,
            ) if activity_page > 1 else "",
            activity_next_url=page_url(
                f"/library/publications/{item['logical_id']}",
                {"tab": "activity", "event_level": event_level,
                 "return_to": return_to},
                activity_page + 1,
            ) if activity_page < activity_pages else "",
            event_level=event_level or "",
            manifest=manifest, metadata=metadata, metadata_fields=fields,
            artifacts=artifacts,
            book=book,
            book_metadata=metadata,
            book_review_policy=db.get_book_review_policy(book_id) if book_id else None,
            effective_review_policy=(
                db.effective_review_policy(book, ctx.settings.review_policy)
                if book else ctx.settings.review_policy
            ),
            framing_status=_framing_status(ctx.settings, book) if book else {
                "policy": None, "recorded": False, "outdated": False,
                "current_policy": ctx.settings.framing,
            },
            active_job=db.active_job_for(book_id) if book_id else None,
            exporter_outdated=bool(
                book and book.get("exporter_version")
                and book.get("exporter_version") != KFX_EXPORTER_VERSION
            ),
        )

    @app.get("/library/publications/{logical_id}",
             response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_publication(request: Request, logical_id: str, tab: str = "summary",
                       page: int = 1, severity: str = "all",
                       flagged: bool = False,
                       event_level: str | None = None,
                       return_to: str | None = None) -> HTMLResponse:
        projection = build_projection(ctx.settings, db, cache_only=True)
        item = projection.by_id.get(logical_id)
        if item is None:
            raise HTTPException(404, "publication not found")
        return publication_page(request, projection, item, tab=tab, page=page,
                                severity=severity, flagged=flagged,
                                event_level=event_level, return_to=return_to)

    def source_page(request: Request, book: dict[str, Any],
                    projection: Any | None = None,
                    return_to: str | None = None) -> HTMLResponse:
        projection = projection or build_projection(ctx.settings, db, cache_only=True)
        item = find_book_view(projection, int(book["id"]))
        logical = db.get_logical_book(int(book["id"]))
        suppression = next(
            (row for row in db.list_source_suppressions()
             if int(row.get("source_book_id") or 0) == int(book["id"])),
            None,
        )
        return render(
            request, "source.html", "library", book=_book_public(book, ctx.settings),
            publication=item, logical=logical, suppression=suppression,
            return_to=safe_return(return_to, "/library"), current_url=str(request.url),
            events=db.events(book_id=int(book["id"]), limit=20),
            metadata=db.get_book_metadata(int(book["id"])) or {},
            active_job=db.active_job_for(int(book["id"])),
        )

    @app.get("/library/sources/{book_id}", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_source(request: Request, book_id: int,
                  return_to: str | None = None) -> HTMLResponse:
        return source_page(request, book_or_404(book_id), return_to=return_to)

    @app.get("/books/{book_id}", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_book(request: Request, book_id: int, tab: str = "summary",
                page: int = 1, severity: str = "all", flagged: bool = False,
                event_level: str | None = None,
                return_to: str | None = None) -> HTMLResponse:
        projection = build_projection(ctx.settings, db, cache_only=True)
        item = find_book_view(projection, book_id)
        if item is None:
            logical = db.get_logical_book(book_id)
            if logical:
                item = projection.by_id.get(str(logical.get("logical_id") or ""))
        if item is None:
            return source_page(request, book_or_404(book_id), projection)
        return publication_page(request, projection, item, tab=tab, page=page,
                                severity=severity, flagged=flagged,
                                event_level=event_level, return_to=return_to)

    @app.get("/books/{book_id}/gallery", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_gallery(request: Request, book_id: int, severity: str = "all",
                   reason: str = "", page: int = 1, per_page: int = 24,
                   return_to: str | None = None) -> HTMLResponse:
        book = _book_public(book_or_404(book_id), ctx.settings)
        pages = []
        if book.get("metadata_relpath"):
            meta_dir = safe_join(ctx.settings.metadata_dir, book["metadata_relpath"])
            panels_path = meta_dir / "panels.json"
            if panels_path.is_file():
                try:
                    panel_data = json.loads(panels_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    panel_data = None
                _enrich_panel_pages(panel_data)
                if panel_data:
                    preview_dir = meta_dir / "previews"
                    previews = {
                        int(path.stem.split("p")[-1]): path.name
                        for path in preview_dir.glob("preview-p*")
                        if path.is_file()
                    } if preview_dir.is_dir() else {}
                    for panel_page in panel_data.get("pages", []):
                        review = panel_page.get("review") or {}
                        reasons = review.get("reasons", []) or []
                        page_severity = review.get("severity", "none")
                        if severity != "all" and page_severity != severity:
                            continue
                        if reason and reason.casefold() not in " ".join(
                            str(item) for item in reasons
                        ).casefold():
                            continue
                        pages.append({
                            "index": panel_page.get("index", 0),
                            "number": int(panel_page.get("index", 0)) + 1,
                            "panels": len(panel_page.get("panels", [])),
                            "severity": page_severity,
                            "reasons": reasons,
                            "has_preview": (panel_page.get("index", 0) + 1) in previews,
                        })
        per_page = max(6, min(per_page, 100))
        total = len(pages)
        page_count = max(1, (total + per_page - 1) // per_page)
        page = max(1, min(page, page_count))
        shown = pages[(page - 1) * per_page:page * per_page]
        query = {"severity": severity, "reason": reason, "per_page": per_page,
                 "return_to": return_to}
        return render(
            request, "gallery.html", "library", book=book, pages=shown,
            severity=severity, reason=reason, total=total, page=page,
            pages_count=page_count, per_page=per_page,
            prev_url=page_url(f"/books/{book_id}/gallery", query, page - 1) if page > 1 else "",
            next_url=page_url(f"/books/{book_id}/gallery", query, page + 1) if page < page_count else "",
            publication=find_book_view(
                build_projection(ctx.settings, db, cache_only=True), book_id
            ),
            return_to=safe_return(return_to, f"/books/{book_id}"),
            current_url=str(request.url),
        )

    @app.get("/books/{book_id}/edit", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_editor(request: Request, book_id: int, page: int = 1,
                  return_to: str | None = None) -> HTMLResponse:
        book = _book_public(book_or_404(book_id), ctx.settings)
        return render(
            request, "editor.html", "library", book=book, initial_page=max(1, page),
            return_to=safe_return(return_to, f"/books/{book_id}"),
        )

    @app.get("/queue", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_queue(request: Request, view: str = "active", page: int = 1,
                 per_page: int = 25, state: str | None = None) -> HTMLResponse:
        states = None
        if view == "active" and not state:
            states = ("queued", "detecting", "exporting", "validating", "publishing")
        total = db.count_jobs(state=state, states=states)
        per_page = max(5, min(per_page, 100))
        pages = max(1, (total + per_page - 1) // per_page)
        page = max(1, min(page, pages))
        jobs = db.list_jobs(state=state, states=states, limit=per_page,
                            offset=(page - 1) * per_page)
        query = {"view": view, "state": state, "per_page": per_page}
        return render(
            request, "queue.html", "queue", jobs=jobs, total=total,
            page=page, pages=pages, per_page=per_page, view=view, state=state or "",
            paused=db.get_state("worker_paused") == "1",
            counts=db.overview_counts(),
            prev_url=page_url("/queue", query, page - 1) if page > 1 else "",
            next_url=page_url("/queue", query, page + 1) if page < pages else "",
        )

    @app.get("/review", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_review(request: Request, severity: str = "blocking",
                  page: int = 1, per_page: int = 25, q: str | None = None,
                  series: str | None = None) -> HTMLResponse:
        if severity not in {"blocking", "advisory"}:
            severity = "blocking"
        if series:
            books = [
                _book_public(book, ctx.settings)
                for book in db.list_books(review=True if severity == "blocking" else None,
                                          series=series, limit=10000)
            ]
            if severity == "advisory":
                books = [book for book in books if book["review_reasons"]
                         and not book["review_required"]]
        else:
            books = [
                _book_public(book, ctx.settings)
                for book in db.list_review_books(severity=severity, limit=10000)
            ]
        if q:
            needle = q.casefold()
            books = [
                book for book in books
                if needle in str(book.get("title") or "").casefold()
                or needle in str(book.get("series") or "").casefold()
                or needle in str(book.get("relative_path") or "").casefold()
            ]
        total = len(books)
        per_page = max(5, min(per_page, 100))
        pages = max(1, (total + per_page - 1) // per_page)
        page = max(1, min(page, pages))
        shown = books[(page - 1) * per_page:page * per_page]
        projection = build_projection(ctx.settings, db, cache_only=True)
        for book in shown:
            book["publication"] = find_book_view(projection, int(book["id"]))
        query = {"severity": severity, "q": q, "series": series, "per_page": per_page}
        blocking_total = db.count_books(review_state="blocking")
        advisory_total = db.count_books(review_state="advisory")
        return render(
            request, "review.html", "review", books=shown, total=total,
            page=page, pages=pages, per_page=per_page, severity=severity,
            q=q or "", series=series or "", blocking_total=blocking_total,
            advisory_total=advisory_total,
            prev_url=page_url("/review", query, page - 1) if page > 1 else "",
            next_url=page_url("/review", query, page + 1) if page < pages else "",
        )

    @app.get("/activity", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_activity(request: Request, tab: str = "jobs", page: int = 1,
                    per_page: int = 25, level: str | None = None,
                    q: str | None = None) -> HTMLResponse:
        if tab not in {"jobs", "events", "deliveries"}:
            tab = "jobs"
        per_page = max(5, min(per_page, 100))
        jobs: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        deliveries: list[dict[str, Any]] = []
        if tab == "jobs":
            total = db.count_jobs(search=q)
            pages = max(1, (total + per_page - 1) // per_page)
            page = max(1, min(page, pages))
            jobs = db.list_jobs(search=q, limit=per_page, offset=(page - 1) * per_page)
        elif tab == "events":
            total = db.count_events(level=level, search=q)
            pages = max(1, (total + per_page - 1) // per_page)
            page = max(1, min(page, pages))
            events = db.events(limit=per_page, offset=(page - 1) * per_page,
                               level=level, search=q)
        else:
            total = db.count_cwa_handoffs()
            pages = max(1, (total + per_page - 1) // per_page)
            page = max(1, min(page, pages))
            deliveries = db.list_cwa_handoffs(limit=per_page, offset=(page - 1) * per_page)
        query = {"tab": tab, "level": level, "q": q, "per_page": per_page}
        return render(
            request, "activity.html", "activity", tab=tab, jobs=jobs,
            events=events, deliveries=deliveries, total=total, page=page,
            pages=pages, per_page=per_page, level=level or "", q=q or "",
            cwa_status=cwa_service.status(ctx.settings, db),
            cwa_counts=db.cwa_counts(),
            prev_url=page_url("/activity", query, page - 1) if page > 1 else "",
            next_url=page_url("/activity", query, page + 1) if page < pages else "",
        )

    @app.get("/history", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_history(request: Request) -> RedirectResponse:
        return RedirectResponse("/activity", status_code=303)

    @app.get("/plan", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_plan(request: Request) -> RedirectResponse:
        return RedirectResponse("/library?state=exceptions", status_code=303)

    @app.get("/settings", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_settings(request: Request, tab: str = "general") -> HTMLResponse:
        tabs = {"general", "integrations", "detection", "publication", "automation"}
        if tab not in tabs:
            tab = "general"
        return render(
            request, "settings.html", "settings", tab=tab,
            libraries=db.list_libraries(), paused=db.get_state("worker_paused") == "1",
            counts=db.overview_counts(),
            cwa_status=cwa_service.status(ctx.settings, db),
        )

    @app.get("/settings/system", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_system(request: Request) -> HTMLResponse:
        return render(
            request, "system.html", "settings", doctor=doctor_report(),
            counts=db.overview_counts(), paused=db.get_state("worker_paused") == "1",
        )

    @app.get("/system", response_class=HTMLResponse, dependencies=[Depends(_require_read)])
    def ui_system_legacy(request: Request) -> RedirectResponse:
        return RedirectResponse("/settings/system", status_code=303)

    # ---- UI actions ------------------------------------------------

    def redirect(request: Request, to: str, message: str) -> RedirectResponse:
        sep = "&" if "?" in to else "?"
        return RedirectResponse(f"{to}{sep}msg={message}", status_code=303)

    def safe_return(value: str | None, fallback: str) -> str:
        value = str(value or "")
        return value if value.startswith("/") and not value.startswith("//") else fallback

    def queue_message(exc: Exception) -> str:
        return "queue+rejected: " + str(exc).replace(" ", "+")

    @app.post("/ui/scan", dependencies=[Depends(_require_write)])
    def ui_scan(request: Request) -> RedirectResponse:
        ctx.scan_now.set()
        return redirect(request, "/queue", "scan+requested")

    @app.post("/ui/library/bulk", dependencies=[Depends(_require_write)])
    async def ui_library_bulk(request: Request):
        form = await request.form()
        selected = [str(x) for x in form.getlist("logical_id") if str(x)]
        action = str(form.get("bulk_action") or "queue")
        scope = str(form.get("scope") or "page")
        return_to = safe_return(str(form.get("return_to") or ""), "/library")
        projection = build_projection(ctx.settings, db, refresh=True)
        if scope in {"filtered", "all"}:
            library_id = str(form.get("library_id") or "")
            series = str(form.get("series") or "")
            series_items = projection.series_items(library_id, series)
            if scope == "filtered":
                series_items = filter_series_items(
                    series_items,
                    state=str(form.get("state") or "all"),
                    q=str(form.get("q") or "") or None,
                )
            selected = [item["logical_id"] for item in series_items
                        if action_eligible(item, action)]
        else:
            selected = [
                logical_id for logical_id in selected
                if (item := projection.by_id.get(logical_id))
                and action_eligible(item, action)
            ]
        if not selected:
            return redirect(request, return_to, "no+eligible+publications+in+selection")
        if action == "download":
            if len(selected) > 100:
                return redirect(request, return_to, "download+supports+up+to+100+selected+publications")
            book_ids: list[int] = []
            for logical_id in selected:
                item = projection.by_id.get(logical_id)
                if item and item.get("book_id") and item.get("output_url"):
                    book_ids.append(int(item["book_id"]))
            if not book_ids:
                return redirect(request, return_to, "no+published+KFX+in+selection")
            return zip_response(book_ids)
        try:
            result = queue_publications(
                ctx.settings, db, selected,
                allow_existing=action == "reexport",
                projection=projection,
            )
        except PublicationError as exc:
            return redirect(request, return_to, queue_message(exc))
        queued = int(result["queued"])
        return redirect(
            request, return_to,
            f"{queued}+publications+queued" if action == "queue"
            else f"{queued}+publications+re-export+queued",
        )

    @app.post("/ui/publications/{logical_id}/queue",
              dependencies=[Depends(_require_write)])
    async def ui_publication_queue(request: Request, logical_id: str) -> RedirectResponse:
        form = await request.form()
        action = str(form.get("action") or "convert")
        if action not in {"convert", "redetect", "reexport"}:
            action = "convert"
        return_to = safe_return(str(form.get("return_to") or ""),
                                f"/library/publications/{logical_id}")
        try:
            queue_publications(
                ctx.settings, db, [logical_id],
                action="redetect" if action == "redetect" else "convert",
                allow_existing=action in {"reexport", "redetect"},
            )
        except PublicationError as exc:
            return redirect(request, return_to, queue_message(exc))
        return redirect(request, return_to, "publication+queued")

    @app.post("/ui/series/mode", dependencies=[Depends(_require_write)])
    async def ui_series_mode(request: Request) -> RedirectResponse:
        form = await request.form()
        library_id = str(form.get("library_id") or "")
        series = str(form.get("series") or "")
        mode = str(form.get("publication_mode") or "volume")
        return_to = safe_return(str(form.get("return_to") or ""),
                                "/library")
        if library_id and series and mode in {"volume", "mixed", "chapter"}:
            db.set_series_publication_mode(library_id, series, mode)
        return redirect(request, return_to, "series+publication+mode+updated")

    @app.post("/ui/series/settings", dependencies=[Depends(_require_write)])
    async def ui_series_settings_update(request: Request) -> RedirectResponse:
        form = await request.form()
        library_id = str(form.get("library_id") or "")
        series = str(form.get("series") or "")
        mode = str(form.get("publication_mode") or "volume")
        policy = str(form.get("policy") or "inherit")
        return_to = safe_return(str(form.get("return_to") or ""), "/library")
        if library_id and series:
            if mode in {"volume", "mixed", "chapter"}:
                db.set_series_publication_mode(library_id, series, mode)
            if policy == "inherit":
                db.set_series_review_policy(library_id, series, None)
            elif policy in {"require", "warn", "full-page"}:
                db.set_series_review_policy(library_id, series, policy)
        return redirect(request, return_to, "series+settings+updated")

    @app.post("/ui/books/{book_id}/convert", dependencies=[Depends(_require_write)])
    def ui_convert(request: Request, book_id: int) -> RedirectResponse:
        try:
            enqueue(book_id, "convert")
        except HTTPException as exc:
            return redirect(request, f"/books/{book_id}", queue_message(Exception(exc.detail)))
        return redirect(request, f"/books/{book_id}", "conversion+queued")

    @app.post("/ui/books/{book_id}/redetect", dependencies=[Depends(_require_write)])
    def ui_redetect(request: Request, book_id: int) -> RedirectResponse:
        try:
            enqueue(book_id, "redetect")
        except HTTPException as exc:
            return redirect(request, f"/books/{book_id}", queue_message(Exception(exc.detail)))
        return redirect(request, f"/books/{book_id}", "redetection+queued")

    @app.post("/ui/jobs/{job_id}/cancel", dependencies=[Depends(_require_write)])
    def ui_cancel(request: Request, job_id: int) -> RedirectResponse:
        job_or_404(job_id)
        db.cancel_job(job_id)
        return redirect(request, "/queue", "cancellation+requested")

    @app.post("/ui/jobs/{job_id}/retry", dependencies=[Depends(_require_write)])
    def ui_retry(request: Request, job_id: int) -> RedirectResponse:
        job = job_or_404(job_id)
        try:
            validate_book_queue(
                ctx.settings, db, book_or_404(int(job["book_id"])),
                action=str(job.get("action") or "convert"),
            )
            db.retry_job(job_id)
        except (PublicationError, HTTPException) as exc:
            detail = getattr(exc, "detail", str(exc))
            return redirect(request, "/queue", queue_message(Exception(detail)))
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
        framing = str(form.get("framing", ""))
        if framing in {"adaptive", "legacy"}:
            updated["framing"] = framing
        detector = str(form.get("detector", ""))
        if detector in {"kumiko", "model", "hybrid", "multipass"}:
            updated["detector"] = detector
        backend = str(form.get("inference_backend", ""))
        if backend in {"onnx-cpu", "ncnn-cpu", "ncnn-vulkan", "auto"}:
            updated["inference_backend"] = backend
        updated["allow_software_vulkan"] = (
            str(form.get("allow_software_vulkan", "")) == "on"
        )
        updated["inference_fallback_cpu"] = (
            str(form.get("inference_fallback_cpu", "")) == "on"
        )
        old_mangarr_url = ctx.settings.metadata.mangarr_url
        new_mangarr_url = str(form.get("mangarr_url", "")).strip()
        existing_key = ctx.settings.metadata.mangarr_api_key
        typed_key = str(form.get("mangarr_api_key", "")).strip()
        clear_key = form.get("clear_mangarr_api_key") is not None
        if clear_key:
            new_key = ""
        elif typed_key:
            new_key = typed_key
        elif (new_mangarr_url != old_mangarr_url and existing_key
              and form.get("confirm_keep_mangarr_key") is None):
            # Never forward a stored credential to a different server unless
            # the administrator explicitly confirms it.
            new_key = ""
        else:
            new_key = existing_key
        metadata_data = dict(updated.get("metadata") or {})
        metadata_data.update({
            "enabled": str(form.get("metadata_enabled", "")) == "on",
            "mangarr_url": new_mangarr_url,
            "allow_anilist": str(form.get("allow_anilist", "")) == "on",
            "allow_mangaupdates": str(form.get("allow_mangaupdates", "")) == "on",
            "auto_confirm_exact": str(form.get("auto_confirm_exact", "")) == "on",
        })
        metadata_data.pop("api_key_configured", None)
        updated["metadata"] = metadata_data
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
            direction = str(form.get(f"direction_{lib.id}", "")).lower()
            if direction in {"rtl", "ltr"}:
                data["default_direction"] = direction
            libs.append(data)
        updated["libraries"] = libs
        cwa_data = dict(updated.get("cwa") or {})
        cwa_data.update({
            "enabled": str(form.get("cwa_enabled", "")) == "on",
            "exchange_dir": str(form.get("cwa_exchange_dir", "")).strip(),
        })
        for key in ("retry_minutes", "max_attempts", "readiness_max_age_hours"):
            try:
                cwa_data[key] = int(form.get(f"cwa_{key}", cwa_data.get(key)))
            except (TypeError, ValueError):
                pass
        updated["cwa"] = cwa_data
        try:
            candidate = ServiceSettings.from_dict(updated)
        except Exception as exc:
            log.warning("settings validation failed: %s", exc)
            return redirect(request, "/settings", "settings+validation+failed")
        if new_key != existing_key:
            try:
                CredentialStore(ctx.settings.config_dir).set_mangarr_api_key(new_key)
            except OSError:
                return redirect(request, "/settings", "mangarr+credential+save+failed")
        candidate.metadata.mangarr_api_key = new_key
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
        if (new_key != existing_key
                or candidate.metadata.mangarr_url != old_mangarr_url):
            try:
                MetadataCache(candidate.metadata_cache_path).clear_provider("mangarr")
            except OSError:
                log.warning("could not invalidate Mangarr metadata cache")
        if candidate.metadata.mangarr_url != old_mangarr_url:
            db.clear_series_links()
        ctx.settings = candidate
        app.state.ctx.settings = candidate
        return redirect(request, "/settings", "settings+saved")

    @app.post("/ui/settings/mangarr/test", dependencies=[Depends(_require_write)])
    async def ui_mangarr_test(request: Request) -> RedirectResponse:
        form = await request.form()
        current = ctx.settings.metadata
        url = str(form.get("mangarr_url", current.mangarr_url)).strip()
        typed_key = str(form.get("mangarr_api_key", "")).strip()
        if typed_key:
            key = typed_key
        elif url != current.mangarr_url and current.mangarr_api_key:
            if form.get("confirm_keep_mangarr_key") is None:
                return redirect(
                    request, "/settings",
                    "mangarr+test+requires+explicit+credential+confirmation",
                )
            key = current.mangarr_api_key
        else:
            key = current.mangarr_api_key
        if not url:
            return redirect(request, "/settings", "mangarr+url+required")
        try:
            count = MangarrClient(url, key).test_connection()
        except Exception:
            # Never log or render the URL/credential/error detail.
            log.warning("Mangarr connection test failed")
            return redirect(request, "/settings", "mangarr+connection+failed")
        return redirect(
            request, "/settings", f"mangarr+connection+ok+{count}+series"
        )

    def build_current_plan():
        return build_publication_plan(ctx.settings, db, refresh=True)

    @app.get("/api/series", dependencies=[Depends(_require_read)])
    def api_series(library: str | None = None, q: str | None = None,
                   limit: int = 100, offset: int = 0) -> dict[str, Any]:
        projection = build_projection(ctx.settings, db, cache_only=True)
        rows = projection.series_rows
        if library:
            rows = [row for row in rows if row["library_id"] == library]
        if q:
            needle = q.casefold()
            rows = [row for row in rows if needle in row["series"].casefold()]
        total = len(rows)
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        return {"series": rows[offset:offset + limit], "total": total,
                "limit": limit, "offset": offset}

    @app.get("/api/publications", dependencies=[Depends(_require_read)])
    def api_publications(library: str | None = None, series: str | None = None,
                         ready: bool | None = None, limit: int = 100,
                         offset: int = 0) -> dict[str, Any]:
        projection = build_projection(ctx.settings, db, cache_only=True)
        rows = projection.items
        if library:
            rows = [row for row in rows
                    if row["sources"] and row["sources"][0].get("library_id") == library]
        if series:
            rows = [row for row in rows if row["series"] == series]
        if ready is not None:
            rows = [row for row in rows if bool(row["ready"]) is ready]
        total = len(rows)
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        cleaned = []
        for row in rows[offset:offset + limit]:
            cleaned.append({
                key: value for key, value in row.items()
                if key not in {"plan_item", "book", "logical", "metadata"}
            })
        return {"publications": cleaned, "total": total,
                "limit": limit, "offset": offset}

    @app.get("/api/publications/{logical_id}", dependencies=[Depends(_require_read)])
    def api_publication(logical_id: str) -> dict[str, Any]:
        projection = build_projection(ctx.settings, db, cache_only=True)
        item = projection.by_id.get(logical_id)
        if item is None:
            raise HTTPException(404, "publication not found")
        cleaned = {
            key: value for key, value in item.items()
            if key not in {"plan_item", "book", "logical", "metadata"}
        }
        cleaned["book"] = _book_public(item["book"], ctx.settings) if item.get("book") else None
        cleaned["metadata"] = item.get("metadata") or {}
        return cleaned

    @app.post("/api/publications/queue", dependencies=[Depends(_require_write)])
    async def api_publications_queue(request: Request) -> dict[str, Any]:
        payload = await request.json()
        if not isinstance(payload, dict) or not payload.get("confirm"):
            raise HTTPException(400, "confirm=true is required to queue publications")
        selected = [str(value) for value in payload.get("logical_ids", []) if str(value)]
        requested = str(payload.get("action") or "convert")
        if requested not in {"convert", "redetect", "reexport"}:
            raise HTTPException(400, "action must be convert, reexport or redetect")
        try:
            return queue_publications(
                ctx.settings, db, selected,
                action="redetect" if requested == "redetect" else "convert",
                allow_existing=bool(payload.get("allow_existing", False))
                or requested in {"reexport", "redetect"},
            )
        except PublicationError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/deliveries", dependencies=[Depends(_require_read)])
    def api_deliveries(status: str | None = None, limit: int = 100,
                       offset: int = 0) -> dict[str, Any]:
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        return {
            "deliveries": db.list_cwa_handoffs(status=status, limit=limit, offset=offset),
            "total": db.count_cwa_handoffs(status=status),
            "limit": limit, "offset": offset,
            "status": cwa_service.status(ctx.settings, db),
        }

    @app.get("/api/plan", dependencies=[Depends(_require_read)])
    def api_plan() -> dict[str, Any]:
        return build_current_plan().to_dict()

    @app.post("/api/plan/queue", dependencies=[Depends(_require_write)])
    async def api_plan_queue(request: Request) -> dict[str, Any]:
        payload = await request.json()
        if not payload.get("confirm"):
            raise HTTPException(400, "confirm=true is required to queue planned books")
        selected = [str(x) for x in payload.get("logical_ids", []) if str(x)]
        if not selected:
            raise HTTPException(400, "logical_ids must contain at least one item")
        try:
            result = queue_publications(ctx.settings, db, selected)
        except PublicationError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {
            "queued": result["queued"],
            "book_ids": [job["book_id"] for job in result["jobs"]],
            "logical_ids": result["logical_ids"],
        }

    @app.post("/ui/plan/queue", dependencies=[Depends(_require_write)])
    async def ui_plan_queue(request: Request) -> RedirectResponse:
        form = await request.form()
        selected = [str(x) for x in form.getlist("logical_id") if str(x)]
        if str(form.get("confirm", "")) != "on" or not selected:
            return redirect(request, "/library", "plan+selection+confirmation+required")
        try:
            result = queue_publications(ctx.settings, db, selected)
        except PublicationError:
            return redirect(request, "/library", "plan+selection+not+ready")
        return redirect(request, "/library", f"plan+queued+{result['queued']}")

    @app.get("/api/cwa/status", dependencies=[Depends(_require_read)])
    def api_cwa_status() -> dict[str, Any]:
        return cwa_service.status(ctx.settings, db)

    @app.post("/api/cwa/submit-completed", dependencies=[Depends(_require_write)])
    async def api_cwa_submit_completed(request: Request) -> dict[str, Any]:
        payload = await request.json()
        if not payload.get("confirm"):
            raise HTTPException(400, "confirm=true is required to submit completed books")
        try:
            return cwa_service.submit_completed(ctx.settings, db)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/ui/cwa/submit-completed", dependencies=[Depends(_require_write)])
    async def ui_cwa_submit_completed(request: Request) -> RedirectResponse:
        form = await request.form()
        if str(form.get("confirm", "")) != "on":
            return redirect(request, "/activity?tab=deliveries",
                            "cwa+submit+confirmation+required")
        try:
            result = cwa_service.submit_completed(ctx.settings, db)
        except Exception as exc:
            log.warning("CWA submit completed failed: %s", exc)
            return redirect(request, "/activity?tab=deliveries", "cwa+submit+failed")
        return redirect(
            request, "/activity?tab=deliveries",
            f"cwa+submitted+{result['submitted']}+failed+{result['failed']}+skipped+{result['skipped']}",
        )

    @app.get("/settings/series", response_class=HTMLResponse,
             dependencies=[Depends(_require_read)])
    def ui_series_settings(request: Request) -> HTMLResponse:
        return render(
            request, "series_settings.html", "settings",
            series_rows=db.series_overview(),
            aliases=db.list_series_aliases(),
            libraries=db.list_libraries(),
        )

    @app.post("/ui/books/{book_id}/review-policy",
              dependencies=[Depends(_require_write)])
    async def ui_book_review_policy(request: Request, book_id: int) -> RedirectResponse:
        book_or_404(book_id)
        form = await request.form()
        policy = str(form.get("policy", ""))
        if policy in {"inherit", ""}:
            db.set_book_review_policy(book_id, None)
        elif policy in {"require", "warn", "full-page"}:
            db.set_book_review_policy(book_id, policy)
        return redirect(request, f"/books/{book_id}", "review+policy+updated")

    @app.post("/ui/series/policy", dependencies=[Depends(_require_write)])
    async def ui_series_policy(request: Request) -> RedirectResponse:
        form = await request.form()
        library_id = str(form.get("library_id") or "")
        series = str(form.get("series") or "")
        policy = str(form.get("policy") or "")
        return_to = safe_return(str(form.get("return_to") or ""), "/settings/series")
        if library_id and series:
            if policy in {"inherit", ""}:
                db.set_series_review_policy(library_id, series, None)
            elif policy in {"require", "warn", "full-page"}:
                db.set_series_review_policy(library_id, series, policy)
        return redirect(request, return_to, "series+policy+updated")

    @app.post("/ui/series/alias", dependencies=[Depends(_require_write)])
    async def ui_series_alias(request: Request) -> RedirectResponse:
        form = await request.form()
        library_id = str(form.get("library_id") or "")
        alias = str(form.get("alias") or "").strip()
        canonical = str(form.get("canonical") or "").strip() or None
        return_to = safe_return(str(form.get("return_to") or ""), "/settings/series")
        if library_id and alias:
            try:
                db.set_series_alias(library_id, alias, canonical)
            except Exception:
                return redirect(request, return_to, "alias+update+failed")
        return redirect(request, return_to, "series+alias+updated")

    @app.post("/ui/books/reexport", dependencies=[Depends(_require_write)])
    async def ui_books_reexport(request: Request) -> RedirectResponse:
        form = await request.form()
        if str(form.get("confirm", "")) != "on":
            return redirect(
                request, "/settings",
                "bulk+re-export+requires+confirmation",
            )
        candidates = db.list_reexport_candidates()
        projection = build_projection(ctx.settings, db, refresh=True)
        selected = [
            item["logical_id"] for book in candidates
            if (item := find_book_view(projection, int(book["id"])))
        ]
        queued = active = failed = 0
        try:
            result = queue_publications(
                ctx.settings, db, selected, allow_existing=True,
                projection=projection,
            )
            queued = int(result["queued"])
            active = int(result["already_active"])
        except PublicationError:
            failed = len(candidates)
        message = f"queued+{queued}+cached+re-exports"
        if active:
            message += f";+{active}+already+active"
        if failed:
            message += f";+{failed}+failed"
        return redirect(request, "/library", message)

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
