"""统一异常体系（模块 14 之二）。

设计：
- 业务代码抛出 AppException(code=..., message=..., http_status=...)
- register_exception_handlers 将其转换为统一 JSON 格式：
      {"code": "KB_NOT_FOUND", "message": "知识库不存在"}
- 未捕获异常统一转 500 INTERNAL_ERROR，原始堆栈只进日志，不泄露给客户端。
"""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


class AppException(Exception):
    """业务异常基类。所有可预期的业务错误都应抛出该类型或其子类。"""

    def __init__(self, code: str, message: str, http_status: int = 400):
        self.code = code
        self.message = message
        self.http_status = http_status
        super().__init__(message)


def _error_body(code: str, message: str) -> dict:
    """统一错误响应体格式。"""
    return {"code": code, "message": message}


def register_exception_handlers(app: FastAPI) -> None:
    """在 FastAPI 应用上注册全局异常处理器。"""

    @app.exception_handler(AppException)
    async def app_exception_handler(_: Request, exc: AppException) -> JSONResponse:
        logger.warning("业务异常: code=%s message=%s", exc.code, exc.message)
        return JSONResponse(
            status_code=exc.http_status,
            content=_error_body(exc.code, exc.message),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # FastAPI 参数校验失败，统一格式化，便于前端提示
        logger.warning("参数校验失败: %s", exc.errors())
        return JSONResponse(
            status_code=422,
            content=_error_body("VALIDATION_ERROR", "请求参数不合法"),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        _: Request, exc: Exception
    ) -> JSONResponse:
        # 兜底：未知异常只记日志，不向客户端泄露内部细节
        logger.exception("未处理异常: %s", exc)
        return JSONResponse(
            status_code=500,
            content=_error_body("INTERNAL_ERROR", "服务器内部错误"),
        )
