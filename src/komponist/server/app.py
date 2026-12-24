"""FastAPI application for the self-hosted Komponist render service."""
from __future__ import annotations

import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse

from .bundle import BundleError
from .config import ServerSettings
from .service import RenderService, ServerBusy


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, separator, token = header.partition(" ")
    if not separator or scheme.lower() != "bearer":
        return None
    return token.strip() or None


def create_app(
    settings: ServerSettings,
    service: RenderService | None = None,
) -> FastAPI:
    render_service = service or RenderService(settings)

    def require_auth(request: Request) -> None:
        supplied = _bearer_token(request)
        expected = settings.token
        if supplied is None or not secrets.compare_digest(supplied, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="missing or invalid bearer token",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            render_service.close()

    app = FastAPI(
        title="Komponist",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.service = render_service

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=exc.headers,
        )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/render", status_code=status.HTTP_202_ACCEPTED)
    async def submit_render(
        request: Request,
        main: str = Query("main.ly", max_length=512),
        _: None = Depends(require_auth),
    ) -> dict[str, str | None]:
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip()
        if content_type not in ("application/zip", "application/octet-stream"):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="send the project bundle as application/zip",
            )
        declared = request.headers.get("content-length")
        if declared:
            try:
                if int(declared) > settings.max_upload_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail="upload exceeds the size limit",
                    )
            except ValueError:
                pass
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > settings.max_upload_bytes:
                raise HTTPException(
                    status_code=413,
                    detail="upload exceeds the size limit",
                )
            chunks.append(chunk)
        data = b"".join(chunks)
        from starlette.concurrency import run_in_threadpool

        try:
            job = await run_in_threadpool(render_service.submit, data, main)
        except BundleError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except ServerBusy as exc:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)
            ) from exc
        return job.to_dict()

    @app.get("/v1/jobs/{job_id}")
    def job_status(
        job_id: str,
        _: None = Depends(require_auth),
    ) -> dict[str, str | None]:
        if len(job_id) > 64 or not all(ch in "0123456789abcdef" for ch in job_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
        job = render_service.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
        return job

    @app.get("/v1/jobs/{job_id}/pdf")
    def job_pdf(
        job_id: str,
        _: None = Depends(require_auth),
    ) -> FileResponse:
        if len(job_id) > 64 or not all(ch in "0123456789abcdef" for ch in job_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
        job = render_service.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
        if job["status"] != "done":
            detail = "job failed" if job["status"] == "error" else "render is not finished"
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
        path = render_service.get_pdf(job_id)
        if path is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF not found")
        return FileResponse(path, media_type="application/pdf", filename="score.pdf")

    return app
