from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, detail: str) -> None:
        self.status_code = status_code
        self.code = code
        self.detail = detail
        super().__init__(detail)


def invalid_credentials() -> ApiError:
    return ApiError(
        status.HTTP_401_UNAUTHORIZED,
        "INVALID_CREDENTIALS",
        "Email or password is incorrect",
    )


def session_invalid() -> ApiError:
    return ApiError(
        status.HTTP_401_UNAUTHORIZED,
        "SESSION_INVALID",
        "Session is missing, expired or revoked",
    )


def invalid_verification_code() -> ApiError:
    return ApiError(
        status.HTTP_400_BAD_REQUEST,
        "INVALID_VERIFICATION_CODE",
        "Verification code is wrong or expired",
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.detail},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "code": "INVALID_REQUEST",
                "message": "Request payload failed validation",
            },
        )
