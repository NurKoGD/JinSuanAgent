from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .proposal_docx import build_proposal_docx
from .proposal_revisions import EditableFields, RevisionConflict


router = APIRouter()
BASE = "/api/consultations/{thread_id}/proposals/{run_id}"


class RevisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_revision_id: str = Field(min_length=1, max_length=80)
    fields: EditableFields


@router.get(BASE + "/document")
async def document(thread_id: str, run_id: str, request: Request, revision_id: str = "generated"):
    try:
        return request.app.state.service.documents.document(thread_id, run_id, revision_id)
    except KeyError:
        raise HTTPException(404, "方案或修订版不存在") from None


@router.post(BASE + "/revisions", status_code=201)
async def save_revision(thread_id: str, run_id: str, body: RevisionInput, request: Request):
    try:
        return await run_in_threadpool(
            request.app.state.service.documents.save,
            thread_id, run_id, body.base_revision_id, body.fields.model_dump(),
        )
    except KeyError:
        raise HTTPException(404, "方案或修订版不存在") from None
    except RevisionConflict:
        raise HTTPException(409, "方案已有新修订，请载入最新版本后再保存") from None
    except ValueError:
        raise HTTPException(422, "推荐项必须来自当前方案候选，且只能编辑人工补充字段") from None


@router.get(BASE + "/export.docx")
async def export_document(thread_id: str, run_id: str, request: Request, revision_id: str = "generated"):
    try:
        selected = request.app.state.service.documents.document(thread_id, run_id, revision_id)
    except KeyError:
        raise HTTPException(404, "方案或修订版不存在") from None
    content = await run_in_threadpool(build_proposal_docx, selected)
    filename = f'jinsuan-proposal-r{selected["revision_number"]}.docx'
    return Response(
        content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
