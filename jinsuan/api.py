from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .service import ConsultationBusy, open_service
from .imports_api import router as imports_router
from .proposals_api import router as proposals_router


STATIC = Path(__file__).parent / "static"


class MessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=5000)

    @field_validator("text")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("message cannot be blank")
        return value.strip()


class CreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: str = Field(default="demo-v1", pattern=r"^[A-Za-z0-9_-]{1,64}$")


def create_app(data_dir: Path | None = None, model=None):
    @asynccontextmanager
    async def lifespan(app):
        async with open_service(data_dir=data_dir, model=model) as service:
            app.state.service = service
            yield

    app = FastAPI(title="锦算助手", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError):
        # Do not echo raw input: invalid Unicode cannot be encoded as UTF-8.
        def safe(value):
            return str(value).encode("utf-8", errors="backslashreplace").decode("utf-8")

        details = [{
            "type": safe(item.get("type", "value_error")),
            "loc": [safe(part) for part in item.get("loc", ())],
            "msg": safe(item.get("msg", "内容不符合要求")),
        } for item in error.errors()]
        return JSONResponse({"detail": details}, status_code=422)

    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )

    @app.middleware("http")
    async def same_origin(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            if origin and (
                urlsplit(origin).netloc != request.headers.get("host")
                or urlsplit(origin).scheme != request.url.scheme
            ):
                return JSONResponse({"detail": "不允许跨站修改本地咨询"}, status_code=403)
        length = request.headers.get("content-length", "0")
        if not length.isdigit() or int(length) > 60 * 1024 * 1024:
            return JSONResponse({"detail": "单次上传不能超过60 MiB"}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.get("/")
    async def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/proposal")
    async def proposal_editor():
        return FileResponse(STATIC / "proposal.html")

    @app.get("/api/health")
    async def health(request: Request):
        current = request.app.state.service.model
        return {
            "status": "ok", "mode": getattr(current, "mode", "unconfigured"),
            "model_id": getattr(current, "model_id", None),
            "datasets": request.app.state.service.datasets.list(),
            "dataset_id": "demo-v1", "source_kind": "synthetic",
        }

    @app.get("/api/consultations")
    async def consultations(request: Request):
        return request.app.state.service.list()

    @app.post("/api/consultations", status_code=201)
    async def create(request: Request, body: CreateInput | None = None):
        try:
            return request.app.state.service.create((body or CreateInput()).dataset_id)
        except KeyError:
            raise HTTPException(422, "数据集尚未启用") from None

    @app.get("/api/consultations/{thread_id}/proposals")
    async def proposals(thread_id: str, request: Request):
        try:
            return request.app.state.service.proposals(thread_id)
        except KeyError:
            raise HTTPException(404, "咨询不存在") from None

    @app.get("/api/consultations/{thread_id}")
    async def state(thread_id: str, request: Request):
        try:
            return await request.app.state.service.public_state(thread_id)
        except KeyError:
            raise HTTPException(404, "咨询不存在") from None

    @app.post("/api/consultations/{thread_id}/messages")
    async def send(thread_id: str, body: MessageInput, request: Request):
        try:
            return await request.app.state.service.send(thread_id, body.text)
        except KeyError:
            raise HTTPException(404, "咨询不存在") from None
        except ConsultationBusy:
            raise HTTPException(409, "该咨询仍在处理中") from None
        except RuntimeError:
            raise HTTPException(503, "模型未配置或运行未完成，请检查本地配置后重试") from None

    app.include_router(imports_router)
    app.include_router(proposals_router)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
