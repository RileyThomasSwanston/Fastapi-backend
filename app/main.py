from __future__ import annotations

"""FastAPI gateway app that mounts REST routes and a FastMCP SSE endpoint."""

import logging
from contextlib import asynccontextmanager
from app.core.database import engine, create_schema
from fastapi import FastAPI
from fastmcp import FastMCP

from app.core.http import add_cors, CORSHeaderMiddleware, register_exception_handlers

from app.api.routes.eligibility import router as eligibility_router
from app.api.routes.efax import router as efax_router

from app.api.routes.callflow import router as callflow_router
from app.api.routes.callflow import _ensure_session_columns
from app.api.routes.welcome_call import router as welcome_call_router
from app.api.routes.peak import router as peak_router
from app.api.routes.medicare import router as medicare_router
from app.api.routes.llmw_upload import router as llmw_upload_router
from app.api.routes.insurance_auto_check import router as insurance_auto_check_router
from app.api.routes.insurance import router as stedi_insurance_router
from app.api.routes.axiom_bot import router as axiom_bot_router

from app.mcp.tools import (
    list_history,
    patient_insurance_info,
    make_call,
    finish_call,
)

from app.mcp import marketing_tools as dir_tools
from app.mcp import efax_tools


logging.getLogger("uvicorn.error").info(f"DB in use → {engine.url!s}")

origins = [
    "https://qa-axiom-health.web.app",
    "https://qa-axiom-health.firebaseapp.com",
    "https://dev-axiom-health.web.app",
    "https://dev-axiom-health.firebaseapp.com",
    "https://mvp-axiom-health.web.app",
    "https://mvp-axiom-health.firebaseapp.com",
    "http://8a6020571514.ngrok-free.app",
    "http://localhost:5173",
    "http://localhost:3000",
]

api = FastAPI(title="Axiom API", version="1.0")
add_cors(api, origins)
api.add_middleware(CORSHeaderMiddleware, origins=origins)
register_exception_handlers(api, origins, logger=logging.getLogger("app.api"))


api.include_router(eligibility_router)
api.include_router(callflow_router)
api.include_router(welcome_call_router)
api.include_router(peak_router)
api.include_router(medicare_router)
api.include_router(efax_router)
api.include_router(llmw_upload_router)
api.include_router(insurance_auto_check_router)
api.include_router(stedi_insurance_router)
api.include_router(axiom_bot_router)


@api.get("/health")
async def api_health():
    return {"ok": True}

mcp = FastMCP.from_fastapi(app=api, name="Axiom MCP")

mcp.tool(list_history)
mcp.tool(patient_insurance_info)
mcp.tool(make_call)
mcp.prompt(finish_call)
mcp.tool(efax_tools.send_fax)

mcp.tool(dir_tools.parse_directory)
mcp.tool(dir_tools.search_in_directory)
mcp.tool(dir_tools.export_directory_csv)
mcp.tool(dir_tools.export_directory_json)
mcp.tool(dir_tools.enrich_faxes)

try:
    mcp.tool(dir_tools.check_medicare_eligibility_hets)  # type: ignore[attr-defined]
except AttributeError:
    pass

mcp_app = mcp.sse_app(path="/sse", message_path="/message")

@asynccontextmanager
async def combined_lifespan(app: FastAPI):
    create_schema()
    async with mcp_app.lifespan(app):
        yield

app = FastAPI(title="Gateway", version="1.0", lifespan=combined_lifespan)

add_cors(app, origins)
app.add_middleware(CORSHeaderMiddleware, origins=origins)
register_exception_handlers(app, origins, logger=logging.getLogger("app.gateway"))

app.mount("/api", api)
app.mount("/mcp", mcp_app)

@app.on_event("startup")
async def startup_event():
    _ensure_session_columns()

@app.get("/health")
async def root_health():
    return {"ok": True, "service": "gateway"}
