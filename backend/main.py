import asyncio
import html
import json
import logging
import os
import traceback
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.routing import Route
from fastapi.staticfiles import StaticFiles

from backend.api.chat import router as chat_router
from backend.api.me import router as me_router
from backend.api.upload import router as upload_router
from backend.api.admin import router as admin_router
from backend.api.observability import router as observability_router
from backend.api.resume import router as resume_router
from backend.api.alexa import router as alexa_router
from backend.auth.firebase_auth import verify_firebase_token
from backend.core.config import settings

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

async def _keep_openai_connections_warm(interval_seconds: float = 30.0) -> None:
    """Ping OpenAI on the pooled chat and embedding connections so a question arriving after a quiet
    spell doesn't pay a TLS handshake (~0.6-1s each) inside Alexa's ~8s budget. Model lookups are
    free; the embedding ping costs a negligible fraction of a cent per day."""
    from backend.llm.brain import _get_openai_client
    from backend.rag.embeddings import get_embeddings

    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await _get_openai_client().models.retrieve(settings.openai_chat_model)
            await asyncio.to_thread(get_embeddings().embed_query, "ping")
        except Exception as exc:
            logger.debug("OpenAI keep-warm ping failed: %s", exc)


# Diagnostic Middleware to catch low-level 500 errors
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Initialize SSE transport safely in app state
    logger.info("Initializing Application Lifespan...")
    try:
        from mcp.server.sse import SseServerTransport
        app.state.sse = SseServerTransport("/mcp/messages")
        logger.info("MCP SSE Transport initialized successfully in app.state.")
    except Exception as e:
        logger.error("Failed to initialize SSE Transport: %s", e)
        app.state.sse = None

    required = {
        "OPENAI_API_KEY": settings.openai_api_key,
        "NEO4J_URI": settings.NEO4J_URI,
        "NEO4J_USERNAME": settings.NEO4J_USERNAME,
        "NEO4J_PASSWORD": settings.NEO4J_PASSWORD,
    }
    missing = [key for key, value in required.items() if not value]
    if missing:
        logger.error(
            "Missing required environment variables: %s",
            ", ".join(missing)
        )
    else:
        logger.info("All required environment variables present.")

    # Pre-warm MCP tool schema cache for all roles so the first
    # request for any role does not pay the list_tools() cost.
    try:
        from backend.llm.brain import _load_available_tools
        await asyncio.gather(
            _load_available_tools("student"),
            _load_available_tools("faculty"),
            _load_available_tools("admin"),   # covers HOD
            return_exceptions=True,
        )
        logger.info("MCP tools cache pre-warmed for all roles.")
    except Exception as exc:
        logger.warning("MCP tools cache pre-warm failed: %s", exc)

    # Warm the data paths so the first real question doesn't pay cold-start cost
    # (Chroma client + embedding model + first embedding call, Neo4j connection pool):
    # several seconds cold vs. well under one warm, which matters for Alexa's ~8s budget.
    try:
        from backend.rag.retrieve import retrieve_documents
        from backend.database.neo4j_client import db_client
        await asyncio.gather(
            retrieve_documents("warm up", role="faculty"),
            asyncio.to_thread(db_client.query_students, "MATCH (s:Student) RETURN count(s) AS n"),
            return_exceptions=True,
        )
        logger.info("RAG and Neo4j paths pre-warmed.")
    except Exception as exc:
        logger.warning("RAG/Neo4j pre-warm failed: %s", exc)

    keep_warm_task = asyncio.create_task(_keep_openai_connections_warm())
    yield
    keep_warm_task.cancel()
    # Shutdown
    logger.info("Shutting down Application...")
    from backend.core.observability import flush_on_shutdown
    flush_on_shutdown()

app = FastAPI(
    title=settings.app_name, 
    version="1.1.0-mcp",
    lifespan=lifespan
)

allow_origins = [
    o.strip()
    for o in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:8080,http://127.0.0.1:8080,http://localhost:8000,http://127.0.0.1:8000",
    ).split(",")
    if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Diagnostic Middleware: Capture any unhandled exception and write to a log file
@app.middleware("http")
async def diagnostic_middleware(request: Request, call_next):
    try:
        return await call_next(request)
    except Exception as e:
        error_file = Path(__file__).resolve().parent.parent / "error_traceback.log"
        with open(error_file, "a", encoding="utf-8") as f:
            f.write(f"\n--- ERROR LOG {Path(__file__).name} ---\n")
            f.write(traceback.format_exc())
            f.write("\n---------------------------\n")
        logger.error("DIAGNOSTIC: Caught exception: %s", e)
        return Response("Internal Server Error (Captured by Diagnostic Middleware)", status_code=500)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

# Lazy-load MCP server
def get_mcp_app():
    from backend.mcp.server import app as mcp_app
    return mcp_app

async def _require_mcp_auth(authorization: str | None) -> None:
    await asyncio.to_thread(verify_firebase_token, authorization)

async def _resolve_mcp_actor(authorization: str | None) -> None:
    """Verify the token and bind (uid, role, reg_no) into the MCP tool-call
    contextvar for the lifetime of this connection's protocol loop, so
    process_tool_call enforces RBAC using the caller's real identity instead
    of the 'system' default. Must run in the same task that then calls
    mcp_app.run(...), since that is where tool calls are actually dispatched.
    """
    from backend.mcp.server import set_mcp_actor_context
    from backend.auth.firebase_auth import dev_profile_from_auth_user
    from backend.core.policy import normalize_role
    from backend.database.neo4j_client import db_client

    auth_user = await asyncio.to_thread(verify_firebase_token, authorization)
    profile = dev_profile_from_auth_user(auth_user)
    role = normalize_role(auth_user.role_hint, default="")
    reg_no = auth_user.reg_no_hint

    if profile is not None:
        role = normalize_role(profile.get("role"), default=role)
        reg_no = profile.get("reg_no", reg_no)
    elif not role or (role == "student" and not reg_no):
        db_profile = await asyncio.to_thread(db_client.get_user_profile, auth_user)
        role = normalize_role((db_profile or {}).get("role"), default=role)
        reg_no = reg_no or (db_profile or {}).get("reg_no")

    set_mcp_actor_context(
        auth_user.uid,
        role,
        str(reg_no).strip().upper() if reg_no else None,
    )

@app.get("/mcp/sse")
async def handle_sse(request: Request, authorization: str | None = Header(default=None)):
    await _resolve_mcp_actor(authorization)
    sse = getattr(request.app.state, "sse", None)
    if not sse:
        return Response("SSE Transport not available", status_code=503)
    mcp_app = get_mcp_app()
    async with sse.connect_sse(request.scope, request.receive, request._send) as (read_stream, write_stream):
        await mcp_app.run(read_stream, write_stream, mcp_app.create_initialization_options())
    # The SSE response was already streamed over the raw ASGI send; this empty Response
    # just satisfies FastAPI's return-value handling.
    return Response()


class _MCPMessagesEndpoint:
    """Raw ASGI endpoint: SseServerTransport.handle_post_message writes its own HTTP response,
    which a normal FastAPI route can't wrap without sending a second one."""

    async def __call__(self, scope, receive, send) -> None:
        request = Request(scope, receive)
        try:
            await _require_mcp_auth(request.headers.get("authorization"))
        except HTTPException as exc:
            await JSONResponse({"detail": exc.detail}, status_code=exc.status_code)(scope, receive, send)
            return
        sse = getattr(request.app.state, "sse", None)
        if not sse:
            await Response("SSE Transport not available", status_code=503)(scope, receive, send)
            return
        await sse.handle_post_message(scope, receive, send)


app.router.routes.append(Route("/mcp/messages", endpoint=_MCPMessagesEndpoint(), methods=["POST"]))

app.include_router(chat_router)
app.include_router(me_router)
app.include_router(upload_router, prefix="/api")
app.include_router(admin_router, prefix="/api")
app.include_router(observability_router)
app.include_router(resume_router)
app.include_router(alexa_router)

app.mount("/frontend", StaticFiles(directory=str(FRONTEND_DIR)), name="frontend")



def _page(name: str) -> HTMLResponse:
    """Serve a page with the college's name, logo and email domain filled in."""
    page = (FRONTEND_DIR / name).read_text(encoding="utf-8")
    for placeholder, value in {
        "APP_NAME": settings.app_name,
        "COLLEGE": settings.college_short_name,
        "DEPARTMENT": settings.department_name,
        "EMAIL_DOMAIN": settings.email_domain,
        "LOGO_URL": settings.logo_url,
    }.items():
        page = page.replace("{{" + placeholder + "}}", html.escape(value))
    return HTMLResponse(page)


@app.get("/config.js", include_in_schema=False)
def frontend_config():
    firebase = {key: value for key, value in settings.firebase_web_config.items() if value}
    return Response(
        f"export const firebaseConfig = {json.dumps(firebase)};\n"
        f"export const emailDomain = {json.dumps(settings.email_domain)};\n",
        media_type="text/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/")
def frontend_index():
    # Hardened redirect
    return Response(
        status_code=307,
        headers={"Location": "/login"}
    )


@app.get("/login")
def frontend_login():
    return _page("login.html")


@app.get("/dashboard")
def frontend_dashboard():
    return _page("dashboard.html")


@app.get("/profile")
def frontend_profile():
    return _page("profile.html")


@app.get("/documents")
def frontend_documents():
    return _page("documents.html")


@app.get("/rag-admin")
def frontend_rag_admin():
    return _page("rag_admin.html")


@app.get("/observability")
def frontend_observability():
    return _page("observability.html")


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)
