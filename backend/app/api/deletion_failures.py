"""删除失败记录 API：查看 pending 记录 + 安全重试入口（约束 2）。

重试语义：200=重试后完全清理；207=重试后仍有残留（记录保持 pending）。
"""
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.database import get_db
from app.models.deletion_failure import DeletionFailure
from app.schemas.deletion_failure import DeletionFailureOut
from app.schemas.document import DocumentDeleteResult
from app.services import cleanup

router = APIRouter(prefix="/api/deletion-failures", tags=["deletion-failures"])


@router.get("", response_model=list[DeletionFailureOut])
def list_failures(status: str = "pending", db: Session = Depends(get_db)):
    """删除失败记录列表，默认只看 pending（传 status=resolved 可看审计记录）。"""
    rows = (
        db.query(DeletionFailure)
        .filter(DeletionFailure.status == status)
        .order_by(DeletionFailure.id)
        .all()
    )
    return [DeletionFailureOut.model_validate(r).model_dump() for r in rows]


@router.post("/{failure_id}/retry", response_model=DocumentDeleteResult)
def retry_failure(failure_id: int, db: Session = Depends(get_db)):
    """重试删除：幂等重跑清理流水线，成功后 pending 记录标记 resolved。"""
    failure = db.get(DeletionFailure, failure_id)
    if failure is None:
        raise AppException("FAILURE_NOT_FOUND", "失败记录不存在", http_status=404)
    if failure.status != "pending":
        return JSONResponse(
            status_code=200,
            content=DocumentDeleteResult(
                success=True, message="该失败记录已解决，无需重试"
            ).model_dump(),
        )

    ok = cleanup.retry_deletion(db, failure)
    db.commit()
    if ok:
        return JSONResponse(
            status_code=200,
            content=DocumentDeleteResult(
                success=True, message="重试成功，资源已完全清理"
            ).model_dump(),
        )
    return JSONResponse(
        status_code=207,
        content=DocumentDeleteResult(
            success=False,
            message="重试后仍未完全清理，失败记录保持 pending",
            failure_ids=[failure.id],
        ).model_dump(),
    )
