from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from shared.core.exceptions import SharedException
from shared.core.logger import get_logger
from shared.core.schemas import APIResponse

logger = get_logger(__name__)


def _json(status: int, body: APIResponse) -> JSONResponse:
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"))


async def shared_exception_handler(request: Request, exc: SharedException):
    logger.warning("business error %s: %s", exc.code, exc.message)
    return _json(exc.status_code, APIResponse.fail(exc.code, exc.message, exc.details))


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    fields = [
        {
            "field": ".".join(str(p) for p in e["loc"] if p not in ("body", "query", "path")),
            "message": e["msg"],
            "type": e["type"],
        }
        for e in exc.errors()
    ]
    return _json(422, APIResponse.fail("VALIDATION_ERROR", "요청 값이 올바르지 않습니다.", fields))


async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("unhandled error: %s", exc)
    return _json(500, APIResponse.fail("INTERNAL_SERVER_ERROR", "서버 내부 오류가 발생했습니다."))


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(SharedException, shared_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
