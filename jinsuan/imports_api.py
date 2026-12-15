import csv
import json
from io import BytesIO, StringIO
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from openpyxl import load_workbook
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .ingestion import MAX_FILE_BYTES, Upload, read_table


router = APIRouter()
TABLE_FIELDS = {
    "offerings": ["offering_id", "name", "vram_gib", "max_gpu_count", "region", "source_kind", "active"],
    "prices": ["price_id", "offering_id", "amount_cny", "unit", "effective_from", "effective_to", "source_kind"],
    "knowledge": ["evidence_id", "source_file", "section", "text", "source_kind"],
}


class RestoreInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


async def uploaded(file):
    if not isinstance(file, UploadFile):
        raise HTTPException(422, "请选择文件")
    content = await file.read(MAX_FILE_BYTES + 1)
    result = Upload(file.filename or "upload", content)
    try:
        result.check()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return result


@router.get("/data")
async def data_page():
    return FileResponse(Path(__file__).parent / "static/data.html")


@router.get("/api/datasets")
async def datasets(request: Request):
    return request.app.state.service.datasets.list()


@router.get("/api/datasets/{dataset_id}/versions")
async def versions(dataset_id: str, request: Request):
    return request.app.state.service.datasets.versions(dataset_id)


@router.get("/api/datasets/{dataset_id}/versions/{version_id}")
async def version_detail(dataset_id: str, version_id: str, request: Request):
    try:
        record = request.app.state.service.datasets.version(version_id)
        if record["dataset_id"] != dataset_id:
            raise KeyError
        return record
    except KeyError:
        raise HTTPException(404, "数据版本不存在") from None


@router.post("/api/datasets/{dataset_id}/restore")
async def restore(dataset_id: str, body: RestoreInput, request: Request):
    try:
        return request.app.state.service.datasets.restore(dataset_id, body.version_id)
    except KeyError:
        raise HTTPException(404, "数据版本不存在") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/api/templates/{table}")
async def template(table: str, format: str = "csv"):
    if table not in TABLE_FIELDS or format != "csv":
        raise HTTPException(404, "模板不存在")
    content = StringIO()
    csv.writer(content).writerow(TABLE_FIELDS[table])
    return Response(content.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{table}.csv"'})


def inspect_columns(upload):
    rows = read_table(upload)
    suffix = Path(upload.name).suffix.lower()
    if suffix == ".csv":
        columns = next(csv.reader(StringIO(upload.content.decode("utf-8-sig"))), [])
    elif suffix == ".xlsx":
        book = load_workbook(BytesIO(upload.content), read_only=True, data_only=False)
        try:
            book.active.reset_dimensions()
            columns = [str(value).strip() if value is not None else ""
                       for value in next(book.active.values, [])]
        finally:
            book.close()
    else:
        columns = list(dict.fromkeys(key for row in rows for key in row))
    return {"columns": columns}


@router.post("/api/imports/inspect")
async def inspect(request: Request):
    async with request.form(max_files=1, max_fields=0, max_part_size=MAX_FILE_BYTES) as form:
        upload = await uploaded(form.get("file"))
    try:
        return await run_in_threadpool(inspect_columns, upload)
    except Exception as exc:
        raise HTTPException(422, str(exc)[:300] if isinstance(exc, ValueError) else "文件无法解析，请检查格式") from None


@router.post("/api/imports/preview")
async def preview(request: Request):
    async with request.form(max_files=8, max_fields=8, max_part_size=MAX_FILE_BYTES) as form:
        try:
            mappings = json.loads(form.get("mappings", "{}"))
            if not isinstance(mappings, dict) or any(
                key not in TABLE_FIELDS or not isinstance(value, dict)
                or any(not isinstance(k, str) or not isinstance(v, str) for k, v in value.items())
                for key, value in mappings.items()
            ):
                raise ValueError
            dataset_id = form.get("dataset_id", "")
            source_kind = form.get("source_kind", "")
            label = form.get("label", "导入版本")
            if not all(isinstance(value, str) and len(value) <= 100 for value in (dataset_id, source_kind, label)):
                raise ValueError
            tables, documents = {}, []
            for key, value in form.multi_items():
                if isinstance(value, UploadFile):
                    if key in TABLE_FIELDS and key not in tables:
                        tables[key] = await uploaded(value)
                    elif key == "documents":
                        documents.append(await uploaded(value))
                    else:
                        raise ValueError
        except (ValueError, TypeError):
            raise HTTPException(422, "数据集、字段映射或文件字段不符合格式") from None
    if not tables and not documents:
        raise HTTPException(422, "请至少上传一份业务表或知识资料")
    return await run_in_threadpool(request.app.state.service.datasets.preview_uploads,
                                   dataset_id, source_kind, label, tables, mappings, documents)


@router.post("/api/imports/{preview_id}/activate")
async def activate(preview_id: str, request: Request):
    try:
        return await run_in_threadpool(request.app.state.service.datasets.activate, preview_id)
    except KeyError:
        raise HTTPException(404, "导入预览不存在") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/api/versions/{version_id}/sources/{digest}")
async def source(version_id: str, digest: str, request: Request):
    try:
        metadata, content = request.app.state.service.datasets.source(version_id, digest)
    except KeyError:
        raise HTTPException(404, "本数据版本没有可查看的原文件") from None
    media = "application/pdf" if metadata["name"].lower().endswith(".pdf") else "text/plain; charset=utf-8"
    return Response(content, media_type=media, headers={
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(metadata['name'])}",
        "Cache-Control": "private, max-age=3600",
    })
