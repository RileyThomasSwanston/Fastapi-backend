from __future__ import annotations

import logging
from typing import Iterable, Optional

from fastapi import FastAPI, Request, HTTPException, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware


def add_cors(app: FastAPI, origins: list[str]) -> None:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )


def _apply_cors_headers(response: JSONResponse, origin: Optional[str], origins: Iterable[str]) -> None:
    if origin and origin in origins:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "*"


class CORSHeaderMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: FastAPI, origins: list[str]):
        super().__init__(app)
        self._origins = origins

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        _apply_cors_headers(response, request.headers.get("origin"), self._origins)
        if request.method == "OPTIONS":
            response.headers["Access-Control-Max-Age"] = "86400"
        return response


def register_exception_handlers(
    app: FastAPI,
    origins: list[str],
    *,
    logger: Optional[logging.Logger] = None,
) -> None:
    log = logger or logging.getLogger(__name__)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        response = JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        _apply_cors_headers(response, request.headers.get("origin"), origins)
        return response

    @app.exception_handler(StarletteHTTPException)
    async def starlette_http_exception_handler(request: Request, exc: StarletteHTTPException):
        response = JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        _apply_cors_headers(response, request.headers.get("origin"), origins)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        response = JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": exc.errors(), "body": exc.body},
        )
        _apply_cors_headers(response, request.headers.get("origin"), origins)
        return response

    @app.exception_handler(Exception)
    async def general_exception_handler(request: Request, exc: Exception):
        log.error("Unhandled exception: %s", exc, exc_info=True)
        response = JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error"},
        )
        _apply_cors_headers(response, request.headers.get("origin"), origins)
        return response

