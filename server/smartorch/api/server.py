"""
SmartOrch API — FastAPI, compatible con OpenAI
Endpoints:
  GET  /                       → Web UI
  GET  /health                 → status
  GET  /v1/models              → lista modelos
  POST /v1/chat/completions    → chat principal (con RAG + CoT)
  POST /v1/completions         → completions legacy (autocompletado)
  GET  /smartorch/status       → estado interno detallado
  POST /smartorch/index        → indexar/reindexar directorio
"""
import base64
import hashlib
import os
import time
import uuid
import logging
import threading
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Depends, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.concurrency import iterate_in_threadpool
from pydantic import BaseModel, Field
from typing import Optional
import asyncio

from smartorch.config import HOST, PORT, API_KEY, DEFAULT_API_KEY, MODELS, AGENT_WORK_DIR, exposure_error, model_context_window
from smartorch import __version__
from smartorch.core import ollama_client as ollama, indexer
from smartorch.agent import loop as agent_loop
from smartorch.core import analysis, context, effort as effort_mod, gating, history, orchestrator, workspaces
from smartorch.core import providers, load_monitor, failures

logger = logging.getLogger(__name__)

# ── Conteo global de tokens (como OpenAI/Anthropic) ─────────────────────────
_usage = {
    "total_requests":        0,
    "total_prompt_tokens":   0,
    "total_completion_tokens": 0,
    "session_start":         time.time(),
}

def _record_usage(prompt_tokens: int, completion_tokens: int):
    _usage["total_requests"]          += 1
    _usage["total_prompt_tokens"]     += prompt_tokens
    _usage["total_completion_tokens"] += completion_tokens


# ── Lifespan: cargar índice + auto-index del workspace ──────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    import os
    idx = indexer.get_index()
    if idx.load():
        logger.info(f"[INDEX] Cargado: {idx.size} chunks (TF-IDF)")
    _try_load_rag()
    load_monitor.start()

    # Auto-index AGENT_WORK_DIR si aún no tiene chunks
    if os.path.isdir(AGENT_WORK_DIR) and idx.size == 0:
        asyncio.create_task(_auto_index_workspace(AGENT_WORK_DIR))

    yield


async def _auto_index_workspace(root: str):
    """Indexa AGENT_WORK_DIR en background al arrancar (TF-IDF + ChromaDB)."""
    try:
        n = await asyncio.to_thread(indexer.reindex, root)
        logger.info(f"[AUTO-INDEX] TF-IDF: {n} chunks desde {root}")
        try:
            m = await asyncio.to_thread(_build_rag_index, root)
            logger.info(f"[AUTO-INDEX] RAG: {m} chunks desde {root}")
        except Exception as exc:
            logger.warning("[SERVER] _auto_index_workspace: %s: %s", type(exc).__name__, exc)
    except Exception as e:
        logger.warning(f"[AUTO-INDEX] Falló: {e}")


def _try_load_rag():
    """Intenta cargar el módulo RAG semántico; si no hay deps, usa TF-IDF."""
    from smartorch.rag import embedder
    if not embedder.enabled:
        logger.info("[RAG] desactivado con --no-rag — usando TF-IDF")
        return
    try:
        from smartorch.rag.store import collection_ready
        if collection_ready():
            logger.info("[RAG] ChromaDB listo — búsqueda semántica activa")
        else:
            logger.info("[RAG] ChromaDB vacío — indexa con: python index_project.py <ruta>")
    except ImportError:
        logger.info("[RAG] chromadb no instalado — usando TF-IDF")


app = FastAPI(title="SmartOrch", version=__version__, lifespan=lifespan)

# Solo una web local puede llamar a la API desde un navegador (con la key por defecto, solo la propia:
# ver LocalGuard). La extensión de VS Code llama desde su proceso, no desde el webview.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$",
    allow_methods=["*"],
    allow_headers=["*"],
)



def _csp(script: str = "'self'") -> str:
    return (f"default-src 'none'; script-src {script}; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class SecurityHeaders:
    """Cabeceras de seguridad en todas las respuestas. ASGI puro: no interfiere con el streaming."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "no-referrer")
                headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
            await send(message)

        await self.app(scope, receive, send_with_headers)


_TRUSTED_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}
_EXTRA_HOSTS = {h.strip().lower() for h in os.environ.get("SMARTORCH_TRUSTED_HOSTS", "").split(",") if h.strip()}
_TRUSTED_HOSTS |= _EXTRA_HOSTS


def _host_name(host_header: str) -> str:
    """El Host sin el puerto (`[::1]:8080` -> `[::1]`)."""
    host = host_header.strip().lower()
    if host.startswith("["):
        return host.partition("]")[0] + "]"
    return host.partition(":")[0] if host.count(":") == 1 else host


class LocalGuard:
    """Con la key por defecto (pública) o sin key, la key no protege de un navegador: se exige un Host
    de confianza (contra DNS rebinding) y que, si hay Origin, sea el del propio servidor.
    Con una key propia no se aplica."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and API_KEY in ("", DEFAULT_API_KEY):
            headers = dict(scope["headers"])
            host = headers.get(b"host", b"").decode("latin-1").strip().lower()
            origin = headers.get(b"origin", b"").decode("latin-1").strip().lower()
            if _host_name(host) not in _TRUSTED_HOSTS or (origin and origin.partition("//")[2] != host):
                response = JSONResponse({"detail": "Origen o Host no permitido con la API key por defecto. Define "
                                                   "SMARTORCH_API_KEY o añade el host a SMARTORCH_TRUSTED_HOSTS."},
                                        status_code=403)
                return await response(scope, receive, send)
        await self.app(scope, receive, send)


app.add_middleware(LocalGuard)
app.add_middleware(SecurityHeaders)

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "static")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ── Auth ─────────────────────────────────────────────────────────────────────
async def verify_key(authorization: Optional[str] = Header(None)):
    if not API_KEY:
        return
    token = (authorization or "").removeprefix("Bearer ").strip()
    if token != API_KEY:
        raise HTTPException(status_code=401, detail="API key inválida")


def _pentest_authorized(confirmed: bool = False) -> bool:
    """Pentest solo con confirmación explícita del usuario o SMARTORCH_PENTEST_AUTHORIZED=1."""
    if confirmed:
        return True
    return os.environ.get("SMARTORCH_PENTEST_AUTHORIZED", "").strip().lower() in (
        "1", "true", "yes", "si", "sí",
    )


# ── Schemas ──────────────────────────────────────────────────────────────────
class Message(BaseModel):
    role: str
    content: str
    images: Optional[list[str]] = None

class ChatRequest(BaseModel):
    messages: list[Message]
    model:       Optional[str]   = None
    max_tokens:  Optional[int]   = 2048
    temperature: Optional[float] = 0.3
    stream:      Optional[bool]  = False
    # Extensiones SmartOrch: si viene conversation_id el intercambio se guarda
    # en el historial compartido (web, CLI y editor).
    conversation_id: Optional[str] = None
    source:          Optional[str] = "api"
    workspace:       Optional[str] = None
    title:           Optional[str] = None   # titulo sugerido para una conversacion nueva
    effort:          Optional[str] = "normal"   # rapido | normal | maximo


def _last_user_text(msgs: list[dict]) -> str:
    for m in reversed(msgs):
        if m.get("role") == "user":
            return m.get("content", "")
    return ""


def _persist_turn(req: "ChatRequest", msgs: list[dict], answer: str) -> None:
    if not req.conversation_id:
        return
    try:
        history.save_turn(req.conversation_id, req.source or "api", _last_user_text(msgs), answer, req.workspace, req.title)
    except Exception as e:
        logger.warning(f"[HISTORY] no se pudo guardar: {e}")


class CompletionRequest(BaseModel):
    prompt:      str
    suffix:      Optional[str]   = None   # codigo posterior al cursor (relleno en el medio)
    stop:        Optional[list[str]] = None
    model:       Optional[str]   = None
    max_tokens:  Optional[int]   = 128
    temperature: Optional[float] = 0.1

class IndexRequest(BaseModel):
    root: str


# ── Rutas básicas ─────────────────────────────────────────────────────────────
@app.get("/", include_in_schema=False)
async def web_ui():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"), headers={"Cache-Control": "no-cache", "Content-Security-Policy": _csp()})


@app.get("/smartorch/ui-config", include_in_schema=False)
async def ui_config(request: Request):
    """Config de la web local. La key solo se entrega a clientes en la misma maquina con Host confiable."""
    host_header = _host_name(request.headers.get("host") or "")
    if host_header not in _TRUSTED_HOSTS:
        return {"api_key": "", "auth": bool(API_KEY), "workspace": "", "version": __version__}
    local = (request.client.host if request.client else "") in ("127.0.0.1", "::1", "localhost")
    # CORS admite cualquier puerto de localhost: sin esto, la página de otro servidor local podría leer la key.
    origin = request.headers.get("origin")
    if origin and origin.split("//", 1)[-1].lower() != (request.headers.get("host") or "").strip().lower():
        local = False
    return {
        "api_key":    API_KEY if local else "",
        "auth":       bool(API_KEY),
        "workspace":  workspaces.current_root() or "",
        "donate_url": os.environ.get("SMARTORCH_DONATE_URL", "https://github.com/DARKTOTEM2703/smartorch-vscode"),
        "version":    __version__,
    }


@app.get("/smartorch/dashboard", response_class=HTMLResponse, include_in_schema=False)
async def dashboard():
    return HTMLResponse(_DASHBOARD_HTML, headers={"Content-Security-Policy": _csp(_DASHBOARD_SCRIPT_HASH)})

@app.get("/health")
async def health():
    idx = indexer.get_index()
    rag_chunks = _rag_chunk_count()
    return {
        "status": "ok",
        "service": "SmartOrch",
        "version": __version__,
        "index_chunks": idx.size,
        "rag_chunks": rag_chunks,
        "rag_mode": "semantic" if rag_chunks > 0 else "tfidf",
    }

@app.get("/v1/models", dependencies=[Depends(verify_key)])
async def list_models():
    return {
        "object": "list",
        "data": [
            {"id": m, "object": "model", "owned_by": "smartorch"}
            for m in dict.fromkeys(MODELS.values())   # sin duplicados, orden preservado
        ],
    }

@app.get("/smartorch/cache", dependencies=[Depends(verify_key)])
async def cache_stats():
    """Estado del cache semántico de respuestas."""
    from smartorch.core import cache as resp_cache
    return resp_cache.stats()


@app.delete("/smartorch/cache", dependencies=[Depends(verify_key)])
async def cache_clear():
    """Limpia el cache semántico."""
    from smartorch.core import cache as resp_cache
    n = resp_cache.clear()
    return {"cleared": n}


@app.get("/smartorch/usage", dependencies=[Depends(verify_key)])
async def usage():
    """Consumo de tokens de esta sesión — como OpenAI/Anthropic usage endpoint."""
    from smartorch.core import cache as resp_cache
    from smartorch.core import failures as failure_log
    from smartorch.core import budget as budget_mod
    fstats = failure_log.get_stats()
    entries = failure_log.get_recent(500)
    costs = [
        budget_mod.estimate_cost(e.get("model", ""), e.get("prompt_tokens", 0),
                                 e.get("cached_tokens", 0), e.get("completion_tokens", 0))
        for e in entries
    ]
    priced = [c for c in costs if c is not None]
    uptime_s  = int(time.time() - _usage["session_start"])
    total_tok = _usage["total_prompt_tokens"] + _usage["total_completion_tokens"]
    reqs      = max(_usage["total_requests"], 1)
    cs        = resp_cache.stats()
    return {
        "session_uptime_s":        uptime_s,
        "total_requests":          _usage["total_requests"],
        "usage": {
            "prompt_tokens":       _usage["total_prompt_tokens"],
            "completion_tokens":   _usage["total_completion_tokens"],
            "total_tokens":        total_tok,
        },
        "averages": {
            "prompt_tokens_per_req":     round(_usage["total_prompt_tokens"] / reqs),
            "completion_tokens_per_req": round(_usage["total_completion_tokens"] / reqs),
        },
        "providers": {
            "calls":          fstats["total"],
            "errors":         fstats["errors"],
            "prompt_tokens":  fstats["prompt_tokens"],
            "cached_tokens":  fstats["cached_tokens"],
            "cache_hit_pct":  round(fstats["cached_tokens"] / fstats["prompt_tokens"] * 100, 1) if fstats["prompt_tokens"] else 0.0,
            "by_provider":    fstats["by_provider"],
        },
        "budget": {
            "max_task_tokens":     budget_mod.MAX_TASK,
            "max_day_tokens":      budget_mod.MAX_DAY,
            "warn_pct":            budget_mod.WARN_PCT,
            "today":               budget_mod.today(),
            "estimated_cost_usd":  round(sum(priced), 4) if priced else None,
        },
        "context": {
            "effective_tokens": providers.active_context_window(),
            "cap_tokens":       getattr(providers, "CLOUD_CONTEXT_CAP", None),
            "local_num_ctx":    effort_mod.current().num_ctx,
        },
        "cache": {
            "entries":       cs["entries"],
            "max":           cs["max"],
            "total_hits":    cs["total_hits"],
            "hit_rate_pct":  round(cs["total_hits"] / reqs * 100, 1),
        },
        "note": "Tokens de sesión (Ollama + cloud). providers.cache_hit_pct mide el prompt caching de DeepSeek/OpenAI.",
    }


@app.get("/smartorch/metrics", dependencies=[Depends(verify_key)])
async def metrics():
    """Dashboard de métricas en formato JSON — para monitoreo."""
    from smartorch.core import cache as resp_cache
    uptime_s = int(time.time() - _usage["session_start"])
    reqs     = max(_usage["total_requests"], 1)
    cs       = resp_cache.stats()
    idx      = indexer.get_index()
    return {
        "uptime_s":          uptime_s,
        "requests":          _usage["total_requests"],
        "tokens_in":         _usage["total_prompt_tokens"],
        "tokens_out":        _usage["total_completion_tokens"],
        "tokens_total":      _usage["total_prompt_tokens"] + _usage["total_completion_tokens"],
        "avg_tokens_in":     round(_usage["total_prompt_tokens"] / reqs),
        "avg_tokens_out":    round(_usage["total_completion_tokens"] / reqs),
        "cache_entries":     cs["entries"],
        "cache_hits":        cs["total_hits"],
        "cache_hit_pct":     round(cs["total_hits"] / reqs * 100, 1),
        "index_chunks":      idx.size,
        "rag_chunks":        _rag_chunk_count(),
        "rag_mode":          _current_rag_mode(),
        "models":            MODELS,
    }


@app.get("/smartorch/status", dependencies=[Depends(verify_key)])
async def status():
    available = ollama.list_models()
    idx = indexer.get_index()
    return {
        "status":      "running",
        "api_url":     f"http://{HOST}:{PORT}",
        "models":      MODELS,
        "ollama":      available,
        "index_chunks": idx.size,
        "rag_chunks":  _rag_chunk_count(),
    }


# ── Chat ─────────────────────────────────────────────────────────────────────
def _derive_conversation(req: ChatRequest, msgs: list[dict], source: Optional[str]) -> None:
    """Clientes que reenvian todo el historial (VS Code/Continue) no mandan conversation_id:
    se deriva uno estable del primer mensaje del usuario para agruparlos en el historial."""
    if req.conversation_id or not source:
        return
    import hashlib
    first = next((m["content"] for m in msgs if m["role"] == "user"), "")
    if not first.strip():
        return
    req.conversation_id = source[:2] + hashlib.sha1(first.encode("utf-8")).hexdigest()[:10]
    req.source = source[:16]


@app.post("/v1/chat/completions", dependencies=[Depends(verify_key)])
async def chat(req: ChatRequest, x_smartorch_source: Optional[str] = Header(None)):
    msgs = [{"role": m.role, "content": m.content, **({"images": m.images} if m.images else {})} for m in req.messages]
    if not msgs:
        raise HTTPException(status_code=400, detail="messages requeridos")
    _derive_conversation(req, msgs, x_smartorch_source)
    _ensure_indexed(req.workspace)
    workspaces.use_root(req.workspace)
    eff = effort_mod.use(req.effort)
    max_tokens = (req.max_tokens or 2048) if eff.name == "normal" else eff.chat.max_tokens

    t0 = time.time()

    if req.stream:
        _persist_turn(req, msgs, "")  # si se detiene o falla, el mensaje no se pierde
        return StreamingResponse(
            _stream_chat(msgs, max_tokens, req.temperature or 0.3, req),
            media_type="text/event-stream",
        )

    result = await asyncio.to_thread(
        orchestrator.run, msgs,
        temperature=req.temperature or 0.3,
        max_tokens=max_tokens,
    )
    _persist_turn(req, msgs, result["content"])

    prompt_tokens = result.get("prompt_tokens") or result.get("context_chars", 0) // 4
    compl_tokens  = result.get("completion_tokens") or len(result["content"]) // 4
    tok_per_sec   = result.get("tokens_per_sec", 0.0)
    ctx_window    = providers.active_context_window() or model_context_window(result["model"])
    ctx_used_pct  = round(prompt_tokens / ctx_window * 100, 1) if prompt_tokens > 0 else 0.0
    _record_usage(prompt_tokens, compl_tokens)

    return {
        "id":      f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object":  "chat.completion",
        "created": int(t0),
        "model":   result["model"],
        "choices": [{
            "index":   0,
            "message": {"role": "assistant", "content": result["content"]},
            "finish_reason": "stop",
        }],
        "usage": {
            "prompt_tokens":     prompt_tokens,
            "completion_tokens": compl_tokens,
            "total_tokens":      prompt_tokens + compl_tokens,
        },
        "smartorch": {
            "task_type":        result.get("task_type"),
            "context_chars":    result.get("context_chars"),
            "elapsed":          round(time.time() - t0, 2),
            "rag_mode":         _current_rag_mode(),
            "tokens_per_sec":   tok_per_sec,
            "context_window":   ctx_window,
            "context_used_pct": ctx_used_pct,
            "confidence":       result.get("confidence", 1.0),
            "thinking":         result.get("thinking", ""),
        },
    }


async def _stream_chat(msgs, max_tokens, temperature, req: Optional["ChatRequest"] = None):
    import json
    import time
    t0 = time.time()
    collected: list[str] = []
    try:
        from smartorch.core import router, chain, compressor

        # Los pasos bloqueantes corren en hilos: el servidor sigue atendiendo salud, aprobaciones, etc.
        # Step 1: Router
        task_type, model = await asyncio.to_thread(router.route, msgs)
        yield f"data: {json.dumps({'type':'status','step':'router','task_type':task_type,'model':model})}\n\n"
        await asyncio.sleep(0)

        # Step 2: RAG
        rag_ctx   = await asyncio.to_thread(_get_rag_context, msgs)
        rag_count = len(rag_ctx.split('\n')) if rag_ctx else 0
        enriched  = list(msgs)
        if rag_ctx:
            for i in range(len(enriched) - 1, -1, -1):
                if enriched[i].get("role") == "user":
                    enriched[i] = {**enriched[i], "content": enriched[i]["content"] + f"\n\n[CONTEXTO DEL PROYECTO]\n```\n{rag_ctx}\n```"}
                    break
        yield f"data: {json.dumps({'type':'status','step':'rag','chunks':rag_count,'mode':_current_rag_mode()})}\n\n"
        await asyncio.sleep(0)

        # Step 3: CoT
        enriched = chain.inject_cot(enriched, task_type)
        fitted   = compressor.fit_context(enriched)
        yield f"data: {json.dumps({'type':'status','step':'cot'})}\n\n"
        await asyncio.sleep(0)

        # Step 3.5: razonar en dos pasos (lo decide el nivel de esfuerzo)
        user_query = _last_user_text(msgs)
        think = orchestrator.decide_thinking(msgs, task_type, user_query, effort_mod.current().chat)
        if think:
            yield f"data: {json.dumps({'type':'status','step':'thinking','model':model})}\n\n"
            await asyncio.sleep(0)

        # Step 4: LLM stream — capturando token_stats al final
        prov = providers.current_provider()
        yield f"data: {json.dumps({'type':'status','step':'llm_start','model':model,'provider':prov,'remote':prov != 'ollama'})}\n\n"
        await asyncio.sleep(0)

        stream_prompt_tokens = 0
        stream_compl_tokens  = 0
        stream_tok_per_sec   = 0.0

        async def _thought_chunks():
            """Respuesta tras razonar en dos pasos (no admite streaming real): se entrega por trozos.
            El razonamiento se emite como evento `thinking` para que la UI lo muestre plegado."""
            import time as _time
            t0_think = _time.time()
            thinking_text, answer = await asyncio.to_thread(orchestrator._thinking_generate, fitted, model, max_tokens, temperature)
            if thinking_text:
                yield {"type": "thinking", "text": thinking_text, "elapsed": round(_time.time() - t0_think, 1)}
            for i in range(0, len(answer), 90):
                yield answer[i:i + 90]
                await asyncio.sleep(0)

        source = _thought_chunks() if think else iterate_in_threadpool(providers.chat_stream(
            model=model, messages=fitted, temperature=temperature, max_tokens=max_tokens))
        async for chunk in source:
            if isinstance(chunk, dict):
                if chunk.get("type") == "token_stats":
                    # Último evento del stream: estadísticas de tokens reales
                    stream_prompt_tokens = chunk.get("prompt_tokens", 0)
                    stream_compl_tokens  = chunk.get("completion_tokens", 0)
                    stream_tok_per_sec   = chunk.get("tokens_per_sec", 0.0)
                elif chunk.get("type") == "thinking":
                    yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
                continue
            collected.append(chunk)
            data = json.dumps({"choices": [{"delta": {"content": chunk}, "finish_reason": None}]})
            yield f"data: {data}\n\n"

        if req is not None:
            _persist_turn(req, msgs, "".join(collected))
        _record_usage(stream_prompt_tokens, stream_compl_tokens)

        # context window usage
        ctx_window  = providers.active_context_window() or model_context_window(model)
        ctx_used_pct = round(stream_prompt_tokens / ctx_window * 100, 1) if stream_prompt_tokens > 0 else 0.0

        # Step 5: done con stats completas
        elapsed = round(time.time() - t0, 1)
        yield f"data: {json.dumps({'type':'done','elapsed':elapsed,'verified':False,'task_type':task_type,'model':model,'provider':providers.current_provider(),'prompt_tokens':stream_prompt_tokens,'completion_tokens':stream_compl_tokens,'tokens_per_sec':stream_tok_per_sec,'context_window':ctx_window,'context_used_pct':ctx_used_pct})}\n\n"

    except Exception as e:
        err = json.dumps({"choices": [{"delta": {"content": f"\n[SmartOrch error: {e}]"}, "finish_reason": "stop"}]})
        yield f"data: {err}\n\n"
    yield "data: [DONE]\n\n"


# ── Completions (autocompletado) ─────────────────────────────────────────────
@app.post("/v1/completions", dependencies=[Depends(verify_key)])
async def complete(req: CompletionRequest):
    primary = req.model or MODELS.get("complete") or MODELS["code"]
    used = primary

    def _run(model: str) -> str:
        # Siempre formato de relleno (FIM): sin suffix el modelo responde con prosa en vez de completar
        return ollama.generate(model=model, prompt=req.prompt, max_tokens=req.max_tokens or 128,
                               temperature=req.temperature or 0.1,
                               suffix=req.suffix if req.suffix is not None else "\n",
                               strip=False,
                               stop=req.stop or ["\n\n", "<|file_sep|>", "<|endoftext|>", "<|fim_pad|>"])

    try:
        try:
            result = await asyncio.to_thread(_run, primary)
        except ConnectionError:
            if primary == MODELS["code"]:
                raise
            used = MODELS["code"]  # el modelo ligero no esta instalado: usar el de codigo
            result = await asyncio.to_thread(_run, used)
    except ConnectionError as e:  # pasa a cada tecla si Ollama está apagado: respuesta clara y sin traza
        raise HTTPException(status_code=503, detail=str(e))
    return {
        "id":      f"cmpl-{uuid.uuid4().hex[:8]}",
        "object":  "text_completion",
        "created": int(time.time()),
        "model":   used,
        "choices": [{"text": result, "index": 0, "finish_reason": "stop"}],
    }


# ── Indexar ──────────────────────────────────────────────────────────────────
@app.post("/smartorch/index", dependencies=[Depends(verify_key)])
async def index_workspace(req: IndexRequest):
    import os
    if not os.path.isdir(req.root):
        raise HTTPException(status_code=400, detail=f"Directorio inválido: {req.root}")

    # TF-IDF siempre
    tfidf_chunks = await asyncio.to_thread(indexer.reindex, req.root)

    # RAG semántico si está disponible
    rag_chunks = 0
    try:
        rag_chunks = await asyncio.to_thread(_build_rag_index, req.root)
    except ImportError:
        pass

    return {
        "status":      "ok",
        "root":        req.root,
        "tfidf_chunks": tfidf_chunks,
        "rag_chunks":  rag_chunks,
    }


@app.get("/smartorch/data-dir", dependencies=[Depends(verify_key)])
async def data_dir_info():
    from smartorch.core import datadir
    return await asyncio.to_thread(datadir.info)


@app.get("/smartorch/learning", dependencies=[Depends(verify_key)])
async def learning_stats():
    """Estadisticas del aprendizaje acumulado."""
    from smartorch.core import learning as LN
    return await asyncio.to_thread(LN.stats)


@app.post("/smartorch/learning/export", dependencies=[Depends(verify_key)])
async def export_dataset():
    """Exporta el dataset de fine-tuning como JSONL (formato Alpaca)."""
    from smartorch.core import learning as LN
    rows = await asyncio.to_thread(LN.export_dataset)
    return {"exported": rows, "path": LN._EXPORT_PATH}


@app.get("/smartorch/security/status", dependencies=[Depends(verify_key)])
async def security_rag_status():
    """Estado del RAG de seguridad (HackTricks + PayloadsAllTheThings) y binarios de pentest."""
    from smartorch.rag import security as S
    from smartorch.agent import tools as T
    return {
        "indexed": not S.needs_index(),
        "chunks":  S.chunk_count(),
        "dir":     str(S.RAG_SECURITY_DIR),
        "pentest_binaries": T.pentest_binaries_status(),
        "security_binaries": T.security_binaries_status(),
    }


@app.get("/smartorch/failures", dependencies=[Depends(verify_key)])
async def get_failures(n: int = 50):
    """Últimas N llamadas al LLM con su proveedor, duración y error (si lo hubo)."""
    entries = await asyncio.to_thread(failures.get_recent, n)
    stats   = await asyncio.to_thread(failures.get_stats)
    return {"entries": entries, "stats": stats}


@app.delete("/smartorch/failures", dependencies=[Depends(verify_key)])
async def clear_failures():
    await asyncio.to_thread(failures.clear)
    return {"status": "ok"}


@app.get("/smartorch/provider", dependencies=[Depends(verify_key)])
async def get_provider(watch: bool = False):
    """Proveedor LLM activo ahora mismo y métricas de carga. `watch` = hay un panel abierto: medir VRAM."""
    if watch:
        load_monitor.touch()
    return {
        "provider": providers.current_provider(),
        "load":     load_monitor.get_stats(),
    }


def _mask_key(v: str) -> str:
    return ("*" * (len(v) - 4) + v[-4:]) if len(v) > 4 else ("*" * len(v) if v else "")


@app.get("/smartorch/providers/catalog", dependencies=[Depends(verify_key)])
async def providers_catalog():
    """Proveedores conocidos que la UI puede ofrecer para 'agregar con un clic'."""
    from smartorch.core import cloud_settings
    return {"catalog": cloud_settings.catalog()}


@app.get("/smartorch/cloud-config", dependencies=[Depends(verify_key)])
async def get_cloud_config():
    """Config de proveedores cloud guardados (las keys se enmascaran, nunca se devuelven enteras)."""
    from smartorch.core import cloud_settings
    from smartorch.core.model_roles import DEFAULT_MODEL_ROLES
    cfg = await asyncio.to_thread(cloud_settings.load)
    cfg["providers"] = {pid: {**p, "api_key": _mask_key(p.get("api_key", ""))}
                       for pid, p in cfg.get("providers", {}).items()}
    # roles por defecto (fast/deep) para que la UI pueda ofrecer "Auto" por proveedor
    cfg["model_roles_default"] = {pid: dict(DEFAULT_MODEL_ROLES.get(pid, {}))
                                  for pid in cfg.get("providers", {})}
    return cfg


class ProviderPatch(BaseModel):
    label:    Optional[str] = None
    base_url: Optional[str] = None
    api_key:  Optional[str] = None
    model:    Optional[str] = None
    free:     Optional[bool] = None
    model_roles: Optional[dict[str, str]] = None   # {fast, deep}: Flash para normal, Pro para máximo


class CloudConfigUpdate(BaseModel):
    cloud_mode:        Optional[str] = None   # "ollama" | "auto" | "<provider_id>"
    active_provider:   Optional[str] = None
    # Porcentajes: con 0 o negativos todo se desviaría al proveedor externo. 101 = no decidir por ese recurso
    offload_vram_pct:  Optional[int] = Field(None, ge=1, le=101)
    offload_cpu_pct:   Optional[int] = Field(None, ge=1, le=101)
    offload_ram_pct:   Optional[int] = Field(None, ge=1, le=101)
    providers: Optional[dict[str, Optional[ProviderPatch]]] = None  # None en un id = borrar ese proveedor


@app.post("/smartorch/cloud-config", dependencies=[Depends(verify_key)])
async def save_cloud_config(body: CloudConfigUpdate):
    """Guarda la configuración de proveedores cloud en disco (merge, no reemplaza lo no enviado)."""
    from smartorch.core import cloud_settings
    patch = body.model_dump(exclude_unset=True)
    if "providers" in patch:
        patch["providers"] = {pid: (p if p is None else {k: v for k, v in p.items() if v is not None})
                              for pid, p in patch["providers"].items()}
    try:
        saved = await asyncio.to_thread(cloud_settings.save, patch)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok", "provider": providers.current_provider(),
            "configured": list(saved.get("providers", {}))}


@app.get("/smartorch/providers/models", dependencies=[Depends(verify_key)])
async def discover_models(provider_id: Optional[str] = None, base_url: Optional[str] = None, api_key: Optional[str] = None):
    """
    Lista los modelos que ofrece una API compatible con OpenAI (GET {base_url}/models).
    Si `provider_id` ya está guardado se usan su base_url/key; si no, hay que pasar ambos.
    Marca cuáles son gratis cuando el catálogo conoce la regla (p. ej. sufijo ':free' en OpenRouter).
    """
    from smartorch.core import cloud_settings
    free_filter = None
    if provider_id:
        saved = cloud_settings.load()["providers"].get(provider_id, {})
        saved_url = saved.get("base_url", "")
        base_url = base_url or saved_url
        if not api_key and saved.get("api_key"):
            if not cloud_settings.same_origin(base_url, saved_url):
                raise HTTPException(status_code=400, detail="La API key guardada es de otro servidor: escríbela de nuevo para usar esta dirección.")
            api_key = saved["api_key"]
        entry = next((p for p in cloud_settings.PROVIDER_CATALOG if p["id"] == provider_id), None)
        free_filter = entry.get("free_filter") if entry else None
    if not base_url or not api_key:
        raise HTTPException(status_code=400, detail="Falta base_url o api_key (propios o de un provider_id guardado)")
    try:
        ids = await asyncio.to_thread(providers.list_models, base_url, api_key)
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))
    models = [{"id": mid, "free": bool(free_filter == "suffix:free" and mid.endswith(":free"))} for mid in ids]
    return {"models": models}


@app.post("/smartorch/security/index", dependencies=[Depends(verify_key)])
async def security_rag_index(sources: Optional[list[str]] = None, force: bool = False):
    """Clona y/o actualiza el RAG de seguridad. Puede tardar varios minutos."""
    from smartorch.rag import security as S
    result = await asyncio.to_thread(S.index, sources, force)
    return result


@app.post("/smartorch/security/search", dependencies=[Depends(verify_key)])
async def security_rag_search(query: str, n: int = 5):
    """Busca en el RAG de seguridad."""
    from smartorch.rag import security as S
    results = await asyncio.to_thread(S.search, query, n)
    return {"results": results, "total": len(results)}


class AgentRequest(BaseModel):
    messages: list[Message]
    workspace: Optional[str] = None
    model: Optional[str] = None
    mode: Optional[str] = "agent"            # agent | plan  (compat: ask/auto_edits/readonly = permisos)
    approval: Optional[str] = None           # ask | auto_edits | readonly
    effort: Optional[str] = "normal"         # rapido | normal | maximo
    max_steps: Optional[int] = None          # override del tope de pasos (None = esfuerzo)
    web: Optional[bool] = False              # busqueda web (cada consulta se aprueba)
    pentest: Optional[bool] = False          # herramientas de pentesting (nmap, gobuster, sqlmap, ffuf, nikto)
    pentest_authorized: Optional[bool] = False  # confirmación explícita de autorización escrita
    conversation_id: Optional[str] = None
    source: Optional[str] = "api"
    title: Optional[str] = None


class AgentDecision(BaseModel):
    call_id: str
    approve: bool


class AgentAnswer(BaseModel):
    call_id: str
    answer: str


class AgentCancel(BaseModel):
    conversation_id: str


@app.post("/smartorch/agent/run", dependencies=[Depends(verify_key)])
async def agent_run(req: AgentRequest):
    """El agente trabaja sobre un workspace con herramientas; lo que modifica o sale a internet espera aprobacion."""
    import json as _json
    msgs = [{"role": m.role, "content": m.content} for m in req.messages]
    if not msgs:
        raise HTTPException(status_code=400, detail="messages requeridos")
    if req.pentest and not _pentest_authorized(bool(req.pentest_authorized)):
        raise HTTPException(
            status_code=403,
            detail=("Pentest requiere autorización explícita. Confirma en la CLI/UI o define "
                    "SMARTORCH_PENTEST_AUTHORIZED=1 (solo objetivos con permiso escrito)."),
        )
    workspace = req.workspace or workspaces.current_root()
    _ensure_indexed(workspace)
    workspaces.use_root(workspace)

    mode, approval = req.mode or "agent", req.approval
    if mode in ("ask", "auto_edits", "readonly"):   # clientes anteriores mandaban los permisos en `mode`
        approval, mode = approval or mode, "agent"
    plan = mode == "plan"
    effort_mod.use(req.effort)

    def save(answer: str):
        if not req.conversation_id:
            return
        try:
            history.save_turn(req.conversation_id, req.source or "api", _last_user_text(msgs),
                              answer, workspace, req.title)
        except Exception as e:
            logger.warning(f"[HISTORY] no se pudo guardar el turno del agente: {e}")

    save("")  # si se detiene o falla, el mensaje no se pierde

    def stream():
        final, log = "", []
        try:
            for ev in agent_loop.run(msgs, workspace or "", req.model, approval or "ask",
                                     req.effort or "normal", plan, bool(req.web), bool(req.pentest),
                                     session_id=req.conversation_id, max_steps=req.max_steps):
                if ev["type"] == "final" and "agent" not in ev:
                    final = ev["content"]
                elif ev["type"] == "done":
                    log = ev.get("tool_log", [])
                    _record_usage(ev.get("prompt_tokens", 0), ev.get("completion_tokens", 0))
                yield f"data: {_json.dumps(ev, ensure_ascii=False)}\n\n"
        finally:
            if req.conversation_id and (final or log):
                head = "_Plan propuesto:_\n\n" if plan and final else ""
                actions = ("\n\n---\n_Acciones del agente:_\n" + "\n".join(f"- {l}" for l in log)) if log else ""
                save(head + final + actions)
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.post("/smartorch/agent/approve", dependencies=[Depends(verify_key)])
async def agent_approve(body: AgentDecision):
    if not agent_loop.registry.decide(body.call_id, body.approve):
        raise HTTPException(status_code=404, detail="No hay una acción pendiente con ese id")
    return {"status": "ok"}


@app.post("/smartorch/agent/answer", dependencies=[Depends(verify_key)])
async def agent_answer(body: AgentAnswer):
    if not agent_loop.registry.decide(body.call_id, body.answer):
        raise HTTPException(status_code=404, detail="No hay una pregunta pendiente con ese id")
    return {"status": "ok"}


@app.post("/smartorch/agent/cancel", dependencies=[Depends(verify_key)])
async def agent_cancel(body: AgentCancel):
    """Detiene la tarea de esa conversación (botón Detener del chat)."""
    return {"cancelled": agent_loop.cancel(body.conversation_id)}


class CheckpointUndo(BaseModel):
    workspace: Optional[str] = None
    id: Optional[str] = None


class DiagnosticsPush(BaseModel):
    workspace: str
    diagnostics: list = []


class MCPServerIn(BaseModel):
    name: str
    command: str
    args: list = []
    env: dict = {}


@app.get("/smartorch/checkpoints", dependencies=[Depends(verify_key)])
async def checkpoints_list(workspace: Optional[str] = None):
    """Puntos de deshacer del proyecto (los crea el agente al editar)."""
    from smartorch.agent import checkpoints
    root = workspace or workspaces.current_root()
    if not root:
        raise HTTPException(status_code=400, detail="indica un workspace")
    return {"checkpoints": [{k: v for k, v in m.items() if not k.startswith("_")}
                            for m in checkpoints.list_all(root)]}


@app.post("/smartorch/checkpoints/undo", dependencies=[Depends(verify_key)])
async def checkpoints_undo(body: CheckpointUndo):
    """Restaura los originales y borra solo los archivos que creó el agente."""
    from smartorch.agent import checkpoints
    root = body.workspace or workspaces.current_root()
    if not root:
        raise HTTPException(status_code=400, detail="indica un workspace")
    result = checkpoints.undo(root, body.id)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "no se pudo deshacer"))
    return result


@app.post("/smartorch/diagnostics", dependencies=[Depends(verify_key)])
async def diagnostics_push(body: DiagnosticsPush):
    """La extensión de VS Code empuja aquí los diagnósticos del LSP."""
    from smartorch.core import diagnostics_store
    return {"stored": diagnostics_store.save(body.workspace, body.diagnostics)}


@app.get("/smartorch/diagnostics", dependencies=[Depends(verify_key)])
async def diagnostics_get(workspace: Optional[str] = None):
    from smartorch.core import diagnostics_store
    root = workspace or workspaces.current_root()
    if not root:
        raise HTTPException(status_code=400, detail="indica un workspace")
    return {"diagnostics": diagnostics_store.get(root) or []}


def _mcp_root(workspace: Optional[str]) -> str:
    root = workspace or workspaces.current_root()
    if not root:
        raise HTTPException(status_code=400, detail="indica un workspace")
    return root


@app.get("/smartorch/mcp", dependencies=[Depends(verify_key)])
async def mcp_list(workspace: Optional[str] = None):
    """Servidores MCP configurados y su estado (herramientas incluidas)."""
    from smartorch.agent import mcp_client
    root = _mcp_root(workspace)
    return {"config": str(mcp_client.mcp_config_path(root)), "servers": mcp_client.mcp_status(root)}


@app.post("/smartorch/mcp/servers", dependencies=[Depends(verify_key)])
async def mcp_add(body: MCPServerIn, workspace: Optional[str] = None):
    """Añade o actualiza un servidor MCP (ejecuta el comando configurado)."""
    from smartorch.agent import mcp_client
    root = _mcp_root(workspace)
    try:
        entry = mcp_client.add_mcp_server(root, body.name, body.command, body.args, body.env)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"ok": True, "server": entry, "servers": mcp_client.mcp_status(root)}


@app.delete("/smartorch/mcp/servers/{name}", dependencies=[Depends(verify_key)])
async def mcp_remove(name: str, workspace: Optional[str] = None):
    from smartorch.agent import mcp_client
    root = _mcp_root(workspace)
    if not mcp_client.remove_mcp_server(root, name):
        raise HTTPException(status_code=404, detail="servidor MCP no encontrado")
    return {"ok": True, "servers": mcp_client.mcp_status(root)}


@app.post("/smartorch/mcp/reload", dependencies=[Depends(verify_key)])
async def mcp_reload(workspace: Optional[str] = None):
    from smartorch.agent import mcp_client
    root = _mcp_root(workspace)
    mcp_client.MCPManager.reset(root)
    return {"servers": mcp_client.mcp_status(root)}


@app.get("/smartorch/capabilities", dependencies=[Depends(verify_key)])
async def capabilities():
    """Lo que la interfaz ofrece: modos, esfuerzos y si la busqueda web esta disponible."""
    from smartorch.agent import web as web_mod
    return {
        "modes": [
            {"id": "ask", "label": "Preguntar", "description": "Chat con el contexto del proyecto. No usa herramientas."},
            {"id": "plan", "label": "Plan", "description": "Investiga y entrega un plan sin modificar nada."},
            {"id": "agent", "label": "Agente", "description": "Lee, edita y ejecuta con tu aprobación."},
        ],
        "efforts": effort_mod.catalog(),
        "approvals": [
            {"id": "ask", "label": "Preguntar siempre"},
            {"id": "auto_edits", "label": "Editar archivos solo"},
            {"id": "readonly", "label": "Solo lectura"},
        ],
        "web": web_mod.enabled(),
    }


def _analysis_root(root: Optional[str]) -> str:
    """Solo se analizan workspaces ya registrados (los que SmartOrch indexa), no cualquier carpeta del disco."""
    import os
    target = root or workspaces.current_root()
    if not target or not os.path.isdir(target):
        raise HTTPException(status_code=400, detail="No hay workspace; indexa uno con /smartorch/index")
    if not workspaces.is_registered(target):
        raise HTTPException(status_code=403, detail="Ese workspace no está registrado; indexalo primero")
    return target


@app.get("/smartorch/analysis", dependencies=[Depends(verify_key)])
async def project_analysis(root: Optional[str] = None, refresh: bool = False):
    target = _analysis_root(root)
    profile = await asyncio.to_thread(analysis.get_profile, target, refresh)
    return {k: v for k, v in profile.items() if not k.startswith("_")}


@app.get("/smartorch/analysis/report", dependencies=[Depends(verify_key)])
async def project_analysis_report(root: Optional[str] = None, refresh: bool = False):
    from fastapi.responses import PlainTextResponse
    target = _analysis_root(root)
    profile = await asyncio.to_thread(analysis.get_profile, target, refresh)
    return PlainTextResponse(analysis.report_markdown(profile), media_type="text/markdown; charset=utf-8")


_map_jobs: dict[str, "threading.Event"] = {}


@app.post("/smartorch/map/build", dependencies=[Depends(verify_key)])
async def project_map_build(root: Optional[str] = None, model: Optional[str] = None):
    """Lanza en segundo plano la construccion del mapa jerarquico (lee cada archivo una vez)."""
    import threading
    from smartorch.core import projectmap
    target = str(Path(_analysis_root(root)).resolve())
    running = _map_jobs.get(target)
    if running is not None and projectmap.status(target).get("progress", {}).get("running"):
        return {"started": False, "reason": "ya se está construyendo"}
    cancel = threading.Event()
    _map_jobs[target] = cancel

    def work():
        try:
            projectmap.build(target, model=model, cancel=cancel)
        except Exception:  # noqa: BLE001 - el error queda en progress["error"]
            pass

    threading.Thread(target=work, daemon=True, name="projectmap").start()
    return {"started": True}


@app.get("/smartorch/map/status", dependencies=[Depends(verify_key)])
async def project_map_status(root: Optional[str] = None):
    from smartorch.core import projectmap
    return projectmap.status(_analysis_root(root))


@app.post("/smartorch/map/cancel", dependencies=[Depends(verify_key)])
async def project_map_cancel(root: Optional[str] = None):
    target = str(Path(_analysis_root(root)).resolve())
    event = _map_jobs.get(target)
    if event is not None:
        event.set()
    return {"cancelled": event is not None}


@app.get("/smartorch/ollama", dependencies=[Depends(verify_key)])
async def ollama_probe():
    """¿Responde Ollama? Barato (2 s de tope) para que las interfaces muestren un aviso con boton de reconectar."""
    import json as _json
    import urllib.request
    from smartorch.config import OLLAMA_URL

    def probe():
        try:
            with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2) as resp:
                return {"running": True, "url": OLLAMA_URL, "model": MODELS["agent"], "models": len(_json.loads(resp.read().decode()).get("models", []))}
        except Exception:  # noqa: BLE001 - cualquier fallo significa "no responde"
            return {"running": False, "url": OLLAMA_URL, "model": MODELS["agent"], "models": 0}
    return await asyncio.to_thread(probe)


@app.get("/smartorch/health", dependencies=[Depends(verify_key)])
async def project_health(root: Optional[str] = None):
    """Salud del proyecto desde el grafo de codigo: duplicados, funciones largas, clases grandes, ciclos."""
    from smartorch.core import codegraph, experience, projectmap
    target = str(Path(_analysis_root(root)).resolve())
    await asyncio.to_thread(codegraph.build, target)
    return {
        "graph": await asyncio.to_thread(codegraph.stats, target),
        "smells": await asyncio.to_thread(codegraph.smells, target),
        "map": projectmap.status(target),
        "experiences": len(experience.listing(target, limit=500)),
    }


@app.get("/smartorch/experiences", dependencies=[Depends(verify_key)])
async def experiences_list(root: Optional[str] = None):
    from smartorch.core import experience
    return {"experiences": experience.listing(_analysis_root(root), limit=100)}


@app.delete("/smartorch/experiences", dependencies=[Depends(verify_key)])
async def experiences_forget(root: Optional[str] = None, id: Optional[int] = None):
    """Olvida una experiencia (id) o todas las de este proyecto."""
    from smartorch.core import experience
    return {"deleted": experience.forget(_analysis_root(root), id)}


# ── Historial compartido (web · CLI · editor) ────────────────────────────────
class ConversationCreate(BaseModel):
    title:     Optional[str] = ""
    source:    Optional[str] = "api"
    workspace: Optional[str] = None
    messages:  Optional[list[Message]] = None


class ConversationRename(BaseModel):
    title: str


class MessageCreate(BaseModel):
    role:    str
    content: str
    source:  Optional[str] = "api"


@app.get("/smartorch/conversations", dependencies=[Depends(verify_key)])
async def list_conversations(q: str = "", limit: int = 100):
    return {"conversations": await asyncio.to_thread(history.list_conversations, limit, q)}


@app.post("/smartorch/conversations", dependencies=[Depends(verify_key)])
async def create_conversation(body: ConversationCreate):
    def _create():
        conv = history.create_conversation(body.title or "", body.source or "api", body.workspace)
        for m in body.messages or []:
            history.add_message(conv["id"], m.role, m.content, body.source or "api")
        return history.get_conversation(conv["id"])
    return await asyncio.to_thread(_create)


@app.get("/smartorch/conversations/{conv_id}", dependencies=[Depends(verify_key)])
async def get_conversation(conv_id: str):
    conv = await asyncio.to_thread(history.get_conversation, conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversación no encontrada")
    return conv


@app.get("/smartorch/conversations/{conv_id}/export", dependencies=[Depends(verify_key)])
async def export_conversation(conv_id: str):
    from fastapi.responses import PlainTextResponse
    md = await asyncio.to_thread(history.export_markdown, conv_id)
    if md is None:
        raise HTTPException(status_code=404, detail="Conversación no encontrada")
    return PlainTextResponse(md, media_type="text/markdown; charset=utf-8")


@app.patch("/smartorch/conversations/{conv_id}", dependencies=[Depends(verify_key)])
async def rename_conversation(conv_id: str, body: ConversationRename):
    if not await asyncio.to_thread(history.rename_conversation, conv_id, body.title):
        raise HTTPException(status_code=404, detail="Conversación no encontrada")
    return {"status": "ok"}


@app.delete("/smartorch/conversations/{conv_id}", dependencies=[Depends(verify_key)])
async def delete_conversation(conv_id: str):
    if not await asyncio.to_thread(history.delete_conversation, conv_id):
        raise HTTPException(status_code=404, detail="Conversación no encontrada")
    return {"status": "ok"}


@app.post("/smartorch/conversations/{conv_id}/messages", dependencies=[Depends(verify_key)])
async def add_conversation_message(conv_id: str, body: MessageCreate):
    def _add():
        history.create_conversation("", body.source or "api", None, conv_id)
        history.add_message(conv_id, body.role, body.content, body.source or "api")
    await asyncio.to_thread(_add)
    return {"status": "ok"}


# ── Helpers RAG ───────────────────────────────────────────────────────────────
def _rag_chunk_count() -> int:
    try:
        from smartorch.rag.store import chunk_count
        return chunk_count()
    except ImportError:
        return 0

def _current_rag_mode() -> str:
    return "semantic" if _rag_chunk_count() > 0 else "tfidf"

def _get_rag_context(msgs: list[dict]) -> str:
    """Estructura analizada del proyecto + fragmentos relevantes (RAG semantico, o TF-IDF de respaldo)."""
    user_text = next((m["content"] for m in reversed(msgs) if m.get("role") == "user"), "")
    return context.build(
        user_text,
        fallback=lambda q: indexer.get_index().search_formatted(q, top_k=4, max_chars=2500) if indexer.get_index().size else "",
    )


_indexing: dict[str, float] = {}  # proyecto -> cuándo se puede volver a intentar (inf: en curso)
_INDEX_RETRY = 600


def _ensure_indexed(workspace: Optional[str]) -> None:
    """La primera vez que se chatea con un workspace nuevo, se registra e indexa en segundo plano."""
    import os
    import threading
    if not workspace or not os.path.isdir(workspace):
        return
    from smartorch.rag import embedder
    key = workspaces.canonical(workspace)
    if workspaces.is_registered(workspace, indexed=embedder.enabled) or time.time() < _indexing.get(key, 0):
        return
    _indexing[key] = float("inf")

    def job():
        try:
            logger.info(f"[AUTO-INDEX] workspace nuevo: {workspace}")
            _build_rag_index(workspace)
            _indexing.pop(key, None)
        except Exception as e:
            _indexing[key] = time.time() + _INDEX_RETRY
            logger.warning(f"[AUTO-INDEX] fallo: {e}. Se reintenta en {_INDEX_RETRY // 60} min")

    threading.Thread(target=job, daemon=True).start()

def _build_rag_index(root: str) -> int:
    from smartorch.core import workspaces
    from smartorch.rag import embedder
    if not embedder.enabled:
        workspaces.register(root, indexed=False)
        return 0
    from smartorch.rag.chunker import index_directory
    from smartorch.rag.store import sync_root
    # Pendiente hasta terminar: si falla la red o se cierra a medias, se completa la próxima vez.
    canonical = workspaces.register(root, indexed=workspaces.is_registered(root, indexed=True))
    chunks = index_directory(root)
    sync_root(canonical, chunks)
    workspaces.register(root)
    return len(chunks)


# ── Iniciar servidor ─────────────────────────────────────────────────────────
_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>SmartOrch · Métricas</title>
<style>
:root{color-scheme:dark;--bg:#111214;--s:#191a1d;--s2:#232529;--b:#2b2d32;--t:#ededef;--dim:#a2a5ad;--a:#35b8d6;--ok:#4cb782;--bad:#e5695e}
*{box-sizing:border-box;margin:0;padding:0}
[hidden]{display:none!important}
body{background:var(--bg);color:var(--t);font:15px/1.5 system-ui,-apple-system,'Segoe UI',sans-serif;font-variant-numeric:tabular-nums}
.page{max-width:1040px;margin:0 auto;padding:28px 24px 48px}
header{display:flex;flex-wrap:wrap;align-items:center;gap:12px 28px;padding-bottom:20px;border-bottom:1px solid var(--b)}
h1{font-size:20px;font-weight:600;line-height:1.3}
.live{display:flex;align-items:center;gap:8px;color:var(--dim);font-size:14px}
.dot{flex:none;width:8px;height:8px;border-radius:50%;background:var(--dim)}
.live[data-state=ok] .dot{background:var(--ok)}
.live[data-state=bad] .dot{background:var(--bad)}
.live[data-state=bad]{color:var(--t)}
nav{display:flex;gap:20px;margin-left:auto}
a{color:var(--dim);text-decoration:none;font-size:14px}
a:hover{color:var(--t);text-decoration:underline;text-underline-offset:4px}
.toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:20px 0}
.note{color:var(--dim);font-size:13px;margin-right:auto}
.btn{min-height:34px;padding:5px 14px;border:1px solid var(--b);border-radius:6px;background:var(--s2);color:var(--t);font:inherit;font-size:14px;cursor:pointer}
.btn:hover{border-color:var(--dim)}
.btn:active{opacity:.8}
.btn:disabled{opacity:.5;cursor:default}
.btn.danger{background:none;color:var(--dim)}
.btn.danger:hover{color:var(--bad);border-color:var(--bad)}
:focus-visible{outline:2px solid var(--a);outline-offset:2px}
.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.card,.panel{background:var(--s);border:1px solid var(--b);border-radius:8px}
.card{padding:18px 20px}
.card-label{font-size:14px;color:var(--dim)}
.card-value{font-size:34px;font-weight:600;line-height:1.2;margin:6px 0 4px;letter-spacing:-.01em}
.card-unit{font-size:13px;color:var(--dim)}
.stale .card-value{color:var(--dim)}
.columns{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-top:28px;align-items:start}
h2{font-size:15px;font-weight:600;margin-bottom:10px}
.item{padding:14px 20px;border-bottom:1px solid var(--b)}
.item:last-child{border-bottom:0}
.line{display:flex;flex-wrap:wrap;justify-content:space-between;gap:2px 16px}
.name{font-family:ui-monospace,Consolas,monospace;font-size:14px;overflow-wrap:anywhere}
.muted{color:var(--dim);font-size:13px}
.bar{height:4px;border-radius:2px;background:var(--b);margin-top:10px;overflow:hidden}
.bar-fill{height:100%;background:var(--a);transition:width .4s ease}
.bar-fill.high{background:var(--bad)}
@media (max-width:760px){
  .grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .columns{grid-template-columns:minmax(0,1fr);gap:24px}
}
@media (max-width:480px){
  .page{padding:20px 16px 40px}
  nav{margin-left:0}
  .note{flex-basis:100%}
  .card{padding:14px}
  .card-value{font-size:26px}
}
@media (prefers-reduced-motion:reduce){.bar-fill{transition:none}}
</style>
</head>
<body>
<div class="page">
<header>
  <h1>Métricas de SmartOrch</h1>
  <div class="live" id="live"><i class="dot"></i><span id="uptime-str">Conectando…</span></div>
  <nav><a href="/">Chat</a><a href="/docs">API Docs</a></nav>
</header>

<div class="toolbar">
  <span class="note">Desde que arrancó el servidor. Se actualiza cada 10 segundos.</span>
  <button class="btn" id="refresh" type="button">Refrescar</button>
  <button class="btn danger" id="clear" type="button">Limpiar caché</button>
</div>

<div class="grid" id="cards">
  <div class="card"><div class="card-label">Peticiones</div><div class="card-value" id="m-reqs">—</div><div class="card-unit">respondidas en esta sesión</div></div>
  <div class="card"><div class="card-label">Tokens de entrada</div><div class="card-value" id="m-tin">—</div><div class="card-unit">leídos por el modelo</div></div>
  <div class="card"><div class="card-label">Tokens de salida</div><div class="card-value" id="m-tout">—</div><div class="card-unit">escritos por el modelo</div></div>
  <div class="card"><div class="card-label">Aciertos de caché</div><div class="card-value" id="m-hit">—</div><div class="card-unit">peticiones sin usar el modelo</div></div>
  <div class="card"><div class="card-label">Respuestas en caché</div><div class="card-value" id="m-ce">—</div><div class="card-unit">guardadas para reutilizar</div></div>
  <div class="card"><div class="card-label">Fragmentos indexados</div><div class="card-value" id="m-rag">—</div><div class="card-unit">de tus proyectos (RAG)</div></div>
</div>

<div class="columns">
  <section><h2>Contexto por petición</h2><div class="panel" id="ctx-bars"><div class="item muted">Cargando…</div></div></section>
  <section><h2>Modelos activos</h2><div class="panel" id="model-table"><div class="item muted">Cargando…</div></div></section>
</div>
</div>

<script>
const $=id=>document.getElementById(id);
function fmtNum(n){if(n>=1e6)return(n/1e6).toFixed(1)+'M';if(n>=1e3)return(n/1e3).toFixed(1)+'k';return String(n)}
function fmtUptime(s){const h=Math.floor(s/3600),m=Math.floor((s%3600)/60);return h?`${h} h ${m} min`:m?`${m} min ${s%60} s`:`${s} s`}
function el(cls,text){const e=document.createElement('div');e.className=cls;if(text!=null)e.textContent=text;return e}
function setLive(state,text){$('live').dataset.state=state;$('uptime-str').textContent=text;$('cards').classList.toggle('stale',state!=='ok')}

// En este equipo el servidor entrega la clave; desde otro se usa la que ya se escribió en el chat.
async function authHeaders(){
  let key='';
  try{key=(await (await fetch('/smartorch/ui-config')).json()).api_key||''}catch{}
  try{key=key||localStorage.getItem('smartorch_key')||''}catch{}
  return {Authorization:`Bearer ${key}`};
}

const ROLES={code:'código',complete:'autocompletado',agent:'agente',security:'seguridad',chat:'chat',compress:'compresión',draft:'borrador'};
const CTX_MAX={'hermes3:8b':8192,'qwen2.5-coder:7b':32768,'qwen2.5-coder:14b':32768,'qwen2.5-coder:1.5b':32768,'llama3.2:3b':8192,'qwen3:4b':32768};

function renderModels(d){
  const models=new Map();
  for(const [role,name] of Object.entries(d.models||{}))models.set(name,[...(models.get(name)||[]),ROLES[role]||role]);
  const avg=d.avg_tokens_in||0,bars=[],rows=[];
  for(const [name,roles] of models){
    const row=el('item');row.append(el('name',name),el('muted',roles.join(', ')));rows.push(row);
    const max=CTX_MAX[name],item=el('item'),line=el('line');
    const pct=max?Math.min(Math.round(avg/max*100),100):0;
    line.append(el('name',name),el('muted',max?`${fmtNum(avg)} de ${fmtNum(max)} tokens (${pct}%)`:`${fmtNum(avg)} tokens de media`));item.append(line);
    if(max){const bar=el('bar'),fill=el('bar-fill'+(pct>=85?' high':''));fill.style.width=pct+'%';bar.append(fill);item.append(bar)}
    bars.push(item);
  }
  $('ctx-bars').replaceChildren(...(d.requests&&bars.length?bars:[el('item muted','Aún no hay peticiones.')]));
  $('model-table').replaceChildren(...(rows.length?rows:[el('item muted','No hay modelos configurados.')]));
}

async function loadMetrics(){
  try{
    const r=await fetch('/smartorch/metrics',{headers:await authHeaders()});
    if(r.status===401){setLive('bad','Falta la API key: escríbela en el Chat y vuelve');return}
    if(!r.ok)throw new Error(r.status);
    const d=await r.json();
    $('m-reqs').textContent=fmtNum(d.requests);
    $('m-tin').textContent=fmtNum(d.tokens_in);
    $('m-tout').textContent=fmtNum(d.tokens_out);
    $('m-hit').textContent=d.cache_hit_pct+'%';
    $('m-ce').textContent=fmtNum(d.cache_entries);
    $('m-rag').textContent=fmtNum(d.rag_chunks||d.index_chunks);
    setLive('ok','En línea desde hace '+fmtUptime(d.uptime_s));
    renderModels(d);
  }catch(e){setLive('bad','Sin conexión con el servidor')}
}

$('refresh').onclick=async e=>{const b=e.currentTarget;b.disabled=true;await loadMetrics();b.disabled=false};
$('clear').onclick=async()=>{
  if(!confirm('¿Limpiar la caché de respuestas? Las próximas peticiones repetidas volverán a usar el modelo.'))return;
  try{const r=await fetch('/smartorch/cache',{method:'DELETE',headers:await authHeaders()});if(!r.ok)throw new Error(r.status)}
  catch(e){alert('No se pudo limpiar la caché.')}
  loadMetrics();
};

loadMetrics();
setInterval(loadMetrics,10000);
</script>
</body>
</html>"""

_DASHBOARD_SCRIPT_HASH = "'sha256-" + base64.b64encode(hashlib.sha256(
    _DASHBOARD_HTML.split("<script>", 1)[1].split("</script>", 1)[0].encode("utf-8")).digest()).decode() + "'"


def start():
    import uvicorn
    problem = exposure_error()
    if problem:
        raise SystemExit(f"[!] {problem}")
    _print_banner()
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")

def _print_banner():
    # Lo que se imprime acaba en registros: la clave propia no se muestra, la de fábrica es pública.
    key = API_KEY if API_KEY == DEFAULT_API_KEY else "la de SMARTORCH_API_KEY" if API_KEY else "sin clave"
    print(f"""
  SmartOrch v{__version__} -- Local AI Orchestrator [FastAPI]
  Modelos pequenos. RAG semantico. Sin pagar.
  -----------------------------------------------
  API (OpenAI):  http://{HOST}:{PORT}/v1/chat/completions
  Web UI:        http://localhost:{PORT}/
  Docs:          http://localhost:{PORT}/docs
  API Key:       {key}
""", flush=True)

if __name__ == "__main__":
    start()
