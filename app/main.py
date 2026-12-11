from __future__ import annotations

import hashlib
import json
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from loguru import logger

from .config import Settings
from .logging_config import configure_logging
from .models import ApiKey, Session, ShareToken, Task
from .providers import AgentProvider, ProviderError, ProviderRegistry, load_provider_registry
from .storage import Storage, create_storage, iso, now

settings = Settings.from_env()
storage: Storage = create_storage(settings.database_url)
providers: ProviderRegistry = load_provider_registry(settings)
client_html = Path(__file__).parent / "static" / "client.html"


def key_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def request_id(value: str | None) -> str:
    if value and len(value) <= 128 and all(character.isalnum() or character in "._:-" for character in value):
        return value
    return str(uuid.uuid4())


def path_session_id(path: str) -> str | None:
    parts = path.strip("/").split("/")
    return parts[1] if len(parts) > 1 and parts[0] == "sessions" else None


def public_task(t: Task) -> dict[str, Any]:
    try: request = json.loads(t.request_json)
    except Exception: request = {}
    try: response = json.loads(t.response_json) if t.response_json else None
    except Exception: response = t.response_json
    session = storage.get_session(t.session_id)
    return {"id": t.id, "session_id": t.session_id, "provider": session.provider if session else None, "upstream_id": t.upstream_id, "request": request,
            "response": response, "status": t.status, "cost": t.cost, "created_at": iso(t.created_at),
            "finished_at": iso(t.finished_at), "error": t.error}


def public_key(k: ApiKey) -> dict[str, Any]:
    return {"id": k.id, "name": k.name, "prefix": k.key_prefix, "created_at": iso(k.created_at), "revoked_at": iso(k.revoked_at), "active": k.revoked_at is None}


def public_session(s: Session) -> dict[str, Any]:
    return {"id": s.id, "provider": s.provider, "created_at": iso(s.created_at), "title": s.title}


def admin_guard(request: Request, authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)) -> None:
    supplied = (authorization or "").removeprefix("Bearer ") or x_admin_token or request.cookies.get("admin_token")
    if settings.admin_token and not secrets.compare_digest(supplied or "", settings.admin_token):
        raise HTTPException(status_code=401, detail="Invalid admin token")


def downstream_key(authorization: str | None = Header(default=None)) -> ApiKey:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Bearer API key required")
    key = storage.find_api_key(key_digest(authorization.split(" ", 1)[1].strip()))
    if not key: raise HTTPException(status_code=401, detail="Invalid or revoked API key")
    return key


def session_for(session_id: str, api_key: ApiKey) -> Session:
    session = storage.get_session(session_id)
    if not session: raise HTTPException(status_code=404, detail="Session not found")
    if session.api_key_id != api_key.id: raise HTTPException(status_code=403, detail="Session does not belong to this key")
    return session


def share_or_key(session_id: str, share_token: str | None, authorization: str | None, write: bool = False) -> tuple[Session, ApiKey | None, ShareToken | None]:
    if share_token:
        share = storage.find_share(key_digest(share_token))
        if not share or share.session_id != session_id: raise HTTPException(status_code=401, detail="Invalid or expired share token")
        if write and share.permission != "interact": raise HTTPException(status_code=403, detail="Share token is view-only")
        session = storage.get_session(session_id)
        if not session: raise HTTPException(status_code=404, detail="Session not found")
        return session, None, share
    if not authorization or not authorization.lower().startswith("bearer "): raise HTTPException(status_code=401, detail="Bearer API key or share token required")
    raw = authorization.split(" ", 1)[1].strip()
    key = storage.find_api_key(key_digest(raw))
    if key: return session_for(session_id, key), key, None
    share = storage.find_share(key_digest(raw)) if raw.startswith("sh_") else None
    if not share or share.session_id != session_id: raise HTTPException(status_code=401, detail="Invalid or revoked API key")
    if write and share.permission != "interact": raise HTTPException(status_code=403, detail="Share token is view-only")
    session = storage.get_session(session_id)
    if not session: raise HTTPException(status_code=404, detail="Session not found")
    return session, None, share


def resolve_provider(name: str | None = None) -> tuple[str, AgentProvider]:
    try:
        return providers.resolve(name)
    except KeyError as exc:
        raise HTTPException(400, str(exc)) from exc


def provider_for_session(session: Session) -> AgentProvider:
    try:
        return providers.get(session.provider)
    except KeyError as exc:
        logger.bind(provider=session.provider, session_id=session.id).error("provider_not_loaded")
        raise HTTPException(503, f"Provider {session.provider!r} is not available") from exc


def ensure_provider_success(status_code: int, payload: Any, headers: dict[str, str]) -> None:
    if status_code >= 400: raise ProviderError(status_code, payload, headers)


def extract_id(payload: Any) -> str | None:
    if isinstance(payload, list):
        for item in payload:
            found = extract_id(item)
            if found: return found
    if isinstance(payload, dict):
        for key in ("id", "session_id", "event_id", "task_id"):
            if isinstance(payload.get(key), str): return payload[key]
        for key in ("data", "session", "event", "task"):
            found = extract_id(payload.get(key))
            if found: return found
    return None


def replace_session_id(payload: Any, external_id: str, upstream_id: str | None = None) -> Any:
    """Only rewrite fields that explicitly identify a session, never event/model ids."""
    if isinstance(payload, list): return [replace_session_id(item, external_id, upstream_id) for item in payload]
    if not isinstance(payload, dict): return payload
    copied = {key: replace_session_id(value, external_id, upstream_id) for key, value in payload.items()}
    if isinstance(copied.get("session_id"), str): copied["session_id"] = external_id
    if upstream_id and copied.get("id") == upstream_id: copied["id"] = external_id
    return copied


def extract_cost(payload: Any) -> float:
    if not isinstance(payload, dict): return 0.0
    for container in (payload.get("usage"), payload.get("cost"), payload):
        if isinstance(container, dict):
            for key in ("cost", "total_cost", "amount"):
                try:
                    if container.get(key) is not None: return float(container[key])
                except (TypeError, ValueError): pass
    return 0.0


def event_status(payload: Any) -> str | None:
    if not isinstance(payload, dict): return None
    value = str(payload.get("status") or payload.get("state") or payload.get("type") or "").lower()
    stop_reason = payload.get("stop_reason")
    if isinstance(stop_reason, dict) and stop_reason.get("type") == "retries_exhausted": return "failed"
    if any(x in value for x in ("failed", "error")): return "failed"
    if any(x in value for x in ("cancel", "interrupt")): return "interrupted"
    if any(x in value for x in ("complete", "completed", "succeed", "finished", "done")): return "succeeded"
    return None


@asynccontextmanager
async def lifespan(_: FastAPI):
    log_file = configure_logging(settings)
    if ({"byteplus", "volcengine"} & set(providers.names)) and not settings.volcengine_api_key:
        logger.warning("BYTEPLUS_API_KEY (or legacy VOLCENGINE_API_KEY) is empty; ModelArk calls will fail")
    logger.bind(providers=providers.names, default_provider=providers.default_name, log_file=str(log_file)).info("service_started")
    for index, raw in enumerate(settings.downstream_api_keys, start=1):
        storage.ensure_api_key(f"env-key-{index}", key_digest(raw), raw[:8])
    try:
        yield
    finally:
        logger.info("service_stopped")
        await logger.complete()


app = FastAPI(title="Cloud Agent Protocol Adapter", version="0.2.0", lifespan=lifespan)


@app.middleware("http")
async def audit_http_request(request: Request, call_next):
    proxy_request_id = request_id(request.headers.get("x-request-id"))
    session_id = path_session_id(request.url.path)
    with logger.contextualize(request_id=proxy_request_id, session_id=session_id):
        started = time.perf_counter()
        log = logger.bind(method=request.method, path=request.url.path)
        level = "DEBUG" if request.url.path in {"/health", "/", "/client", "/client/", "/client.html"} else "INFO"
        log.log(level, "http_request_started")
        try:
            response = await call_next(request)
        except Exception as exc:
            log.bind(duration_ms=round((time.perf_counter() - started) * 1000, 2), error_type=type(exc).__name__).exception("http_request_failed")
            raise
        upstream_request_id = response.headers.get("x-request-id")
        if upstream_request_id and upstream_request_id != proxy_request_id:
            response.headers["X-Upstream-Request-Id"] = upstream_request_id
        response.headers["X-Request-Id"] = proxy_request_id
        log.bind(
            status_code=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            upstream_request_id=upstream_request_id,
        ).log(level, "http_request_completed")
        return response


if settings.cors_allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_allowed_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Agent-Provider"],
        expose_headers=["X-Agent-Provider", "X-Request-Id", "X-Upstream-Request-Id"],
    )


@app.exception_handler(ProviderError)
async def handle_provider_error(_: Request, exc: ProviderError):
    logger.bind(status_code=exc.status_code, upstream_request_id=exc.headers.get("X-Request-Id")).warning("provider_request_failed")
    return JSONResponse(exc.payload, status_code=exc.status_code, headers=exc.headers)


@app.get("/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "providers": providers.names, "default_provider": providers.default_name}


@app.get("/providers")
async def list_providers(api_key: ApiKey = Depends(downstream_key)) -> dict[str, Any]:
    """Return safe provider choices to an authenticated client."""
    return {
        "data": [{"id": name, "default": name == providers.default_name} for name in providers.public_names],
        "default": providers.default_name,
    }


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse("/client", status_code=307)


@app.get("/client", include_in_schema=False)
@app.get("/client/", include_in_schema=False)
@app.get("/client.html", include_in_schema=False)
async def agent_client():
    return FileResponse(client_html, media_type="text/html")


@app.post("/sessions")
async def create_session(body: dict[str, Any], api_key: ApiKey = Depends(downstream_key), x_agent_provider: str | None = Header(default=None)):
    provider_name, provider = resolve_provider(x_agent_provider)
    response = await provider.create_session(body)
    ensure_provider_success(response.status_code, response.payload, response.headers)
    provider_session_id = response.resource_id or extract_id(response.payload)
    if not provider_session_id: raise HTTPException(502, "Provider response did not contain a session id")
    session = storage.create_session(provider_session_id, api_key.id, body.get("title"), provider_name)
    logger.bind(
        session_id=session.id,
        upstream_session_id=provider_session_id,
        provider=provider_name,
        upstream_request_id=response.headers.get("X-Request-Id"),
    ).info("session_created")
    public = replace_session_id(response.payload, session.id, provider_session_id)
    return JSONResponse(public, status_code=response.status_code, headers={**response.headers, "X-Agent-Provider": provider_name})


@app.get("/sessions")
async def list_sessions(limit: int = 50, api_key: ApiKey = Depends(downstream_key)):
    return {"data": [public_session(session) for session in storage.list_sessions(api_key.id, limit)]}


@app.get("/sessions/{session_id}")
async def get_session(session_id: str, request: Request, authorization: str | None = Header(default=None)):
    session, _, _ = share_or_key(session_id, request.query_params.get("share_token"), authorization)
    provider = provider_for_session(session)
    response = await provider.get_session(session.provider_session_id)
    ensure_provider_success(response.status_code, response.payload, response.headers)
    public = replace_session_id(response.payload, session.id, session.provider_session_id)
    return JSONResponse(public, status_code=response.status_code, headers={**response.headers, "X-Agent-Provider": session.provider})


@app.post("/sessions/{session_id}/events")
async def create_event(session_id: str, body: dict[str, Any], request: Request, authorization: str | None = Header(default=None)):
    session, _, _ = share_or_key(session_id, request.query_params.get("share_token"), authorization, write=True)
    provider = provider_for_session(session)
    task = storage.create_task(session.id, body)
    try:
        response = await provider.submit_events(session.provider_session_id, body)
        ensure_provider_success(response.status_code, response.payload, response.headers)
    except ProviderError:
        storage.update_task(task.id, status="failed", finished_at=now(), error="upstream request failed")
        raise
    upstream_event_id = response.resource_id or extract_id(response.payload)
    adapted_status = response.task_status or event_status(response.payload)
    extracted_cost = extract_cost(response.payload)
    task_cost = response.cost if response.cost is not None else (extracted_cost or provider.default_cost)
    values: dict[str, Any] = {"upstream_id": upstream_event_id, "response_json": json.dumps(response.payload, ensure_ascii=False), "cost": task_cost}
    if adapted_status: values["status"] = adapted_status
    if adapted_status in {"succeeded", "failed", "interrupted"}: values["finished_at"] = now()
    storage.update_task(task.id, **values)
    logger.bind(
        session_id=session.id,
        upstream_session_id=session.provider_session_id,
        task_id=task.id,
        upstream_event_id=upstream_event_id,
        provider=session.provider,
        task_status=adapted_status or "running",
        upstream_request_id=response.headers.get("X-Request-Id"),
    ).info("session_event_submitted")
    return JSONResponse(replace_session_id(response.payload, session.id, session.provider_session_id), status_code=response.status_code, headers={**response.headers, "X-Agent-Provider": session.provider})


@app.get("/sessions/{session_id}/events")
async def history(session_id: str, request: Request, authorization: str | None = Header(default=None)):
    session, _, _ = share_or_key(session_id, request.query_params.get("share_token"), authorization)
    provider = provider_for_session(session)
    params = [(key, value) for key, value in request.query_params.multi_items() if key != "share_token"]
    response = await provider.list_events(session.provider_session_id, params)
    ensure_provider_success(response.status_code, response.payload, response.headers)
    return JSONResponse(replace_session_id(response.payload, session.id, session.provider_session_id), status_code=response.status_code, headers={**response.headers, "X-Agent-Provider": session.provider})


@app.get("/sessions/{session_id}/events/stream")
async def event_stream(session_id: str, request: Request, authorization: str | None = Header(default=None), share_token: str | None = Query(default=None)):
    session, _, _ = share_or_key(session_id, share_token, authorization)
    provider = provider_for_session(session)
    params = [(key, value) for key, value in request.query_params.multi_items() if key != "share_token"]
    stream = await provider.stream_events(session.provider_session_id, params)
    async def body() -> AsyncIterator[bytes]:
        buffer = ""
        try:
            async for chunk in stream.iterator:
                yield chunk
                buffer += chunk.decode("utf-8", errors="replace")
                buffer = buffer.replace("\r\n", "\n")
                while "\n\n" in buffer:
                    block, buffer = buffer.split("\n\n", 1)
                    data = "\n".join(line[5:].lstrip() for line in block.splitlines() if line.startswith("data:"))
                    if not data: continue
                    if data == "[DONE]": continue
                    try: payload = json.loads(data)
                    except ValueError: continue
                    upstream_id = extract_id(payload)
                    task = storage.get_active_task(session.id, upstream_id) if upstream_id else None
                    task = task or storage.get_active_task(session.id)
                    if task:
                        terminal = event_status(payload); values: dict[str, Any] = {}
                        cost = extract_cost(payload)
                        if cost: values["cost"] = cost
                        if terminal: values.update(status=terminal, finished_at=now(), response_json=json.dumps(payload, ensure_ascii=False))
                        if values: storage.update_task(task.id, **values)
        finally:
            await stream.close()
    headers = {"Cache-Control":"no-cache", "Connection":"keep-alive", "X-Accel-Buffering":"no", **stream.headers, "X-Agent-Provider": session.provider}
    return StreamingResponse(body(), status_code=stream.status_code, media_type="text/event-stream", headers=headers)


@app.post("/sessions/{session_id}/share")
async def share(session_id: str, body: dict[str, Any] | None = None, api_key: ApiKey = Depends(downstream_key)):
    session = session_for(session_id, api_key); body = body or {}
    permission = body.get("permission", "view")
    if permission not in {"view", "interact"}: raise HTTPException(400, "permission must be view or interact")
    expires = body.get("expires_in")
    expires_at = now() + timedelta(seconds=int(expires)) if expires else None
    raw = "sh_" + secrets.token_urlsafe(32)
    storage.create_share(session.id, key_digest(raw), permission, expires_at)
    logger.bind(session_id=session.id, permission=permission, expires_at=iso(expires_at)).info("session_share_created")
    return {"token": raw, "permission": permission, "expires_at": iso(expires_at), "session_id": session.id}


@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    supplied = request.cookies.get("admin_token")
    if settings.admin_token and not secrets.compare_digest(supplied or "", settings.admin_token):
        return HTMLResponse(LOGIN_HTML, status_code=401)
    return HTMLResponse(ADMIN_HTML)


@app.post("/admin/login")
async def admin_login(request: Request, token: str = Form(...)):
    if settings.admin_token and not secrets.compare_digest(token, settings.admin_token):
        return HTMLResponse(LOGIN_HTML.replace("请输入 ADMIN_TOKEN。", "Token 错误，请重试。"), status_code=401)
    response = RedirectResponse("/admin", status_code=303)
    response.set_cookie("admin_token", token, httponly=True, samesite="strict", secure=request.url.scheme == "https")
    return response


@app.get("/admin/api/tasks", dependencies=[Depends(admin_guard)])
async def admin_tasks(limit: int = 100, status_filter: str | None = Query(default=None, alias="status")):
    return {"items": [public_task(t) for t in storage.list_tasks(limit, status_filter)]}


@app.post("/admin/api/tasks/{task_id}/interrupt", dependencies=[Depends(admin_guard)])
async def interrupt_task(task_id: str):
    task = storage.get_task(task_id)
    if not task: raise HTTPException(404, "Task not found")
    if task.status != "running": raise HTTPException(409, "Only running tasks can be interrupted")
    session = storage.get_session(task.session_id)
    upstream_status = "not-sent"
    if session:
        provider = provider_for_session(session)
        response = await provider.terminate_session(session.provider_session_id)
        upstream_status = str(response.status_code)
        if response.is_error and response.status_code != 404:
            ensure_provider_success(response.status_code, response.payload, response.headers)
    updated = storage.update_task(task.id, status="interrupted", finished_at=now(), error=f"interrupted ({upstream_status})")
    logger.bind(task_id=task.id, session_id=task.session_id, upstream_status=upstream_status).warning("task_interrupted")
    return {"task": public_task(updated), "upstream_status": upstream_status}


@app.get("/admin/api/keys", dependencies=[Depends(admin_guard)])
async def admin_keys(): return {"items": [public_key(k) for k in storage.list_api_keys()]}


@app.post("/admin/api/keys", dependencies=[Depends(admin_guard)])
async def admin_create_key(body: dict[str, Any]):
    name = str(body.get("name") or "unnamed")[:120]
    raw = "ak_" + secrets.token_urlsafe(32)
    key = storage.ensure_api_key(name, key_digest(raw), raw[:8])
    logger.bind(api_key_id=key.id, key_prefix=key.key_prefix).info("downstream_key_created")
    return {"key": raw, "item": public_key(key), "warning": "Save this key now; it will not be shown again."}


@app.delete("/admin/api/keys/{key_id}", dependencies=[Depends(admin_guard)])
async def admin_revoke_key(key_id: str):
    if not storage.revoke_api_key(key_id): raise HTTPException(404, "Active key not found")
    logger.bind(api_key_id=key_id).warning("downstream_key_revoked")
    return {"ok": True}


@app.get("/admin/api/costs", dependencies=[Depends(admin_guard)])
async def admin_costs(): return storage.cost_summary()


@app.get("/admin/api/providers", dependencies=[Depends(admin_guard)])
async def admin_providers(): return {"items": providers.names, "default": providers.default_name}


ADMIN_HTML = r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Agent Proxy 管理台</title><style>
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:1180px;margin:32px auto;padding:0 20px;color:#172033;background:#f6f8fb}h1{margin-bottom:8px}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}.card{background:white;border:1px solid #e4e9f1;border-radius:12px;padding:18px;box-shadow:0 2px 8px #1f3b5d0d}table{width:100%;border-collapse:collapse;background:white}th,td{text-align:left;padding:10px;border-bottom:1px solid #edf0f5;font-size:13px}button{border:0;border-radius:7px;padding:7px 11px;background:#1565d8;color:white;cursor:pointer}button.danger{background:#c62828}input{padding:9px;border:1px solid #ccd5e2;border-radius:7px}section{margin-top:22px}.muted{color:#667085;font-size:13px}.key{font-family:monospace;word-break:break-all}</style></head><body><h1>Agent Proxy 管理台</h1><p class="muted">任务、下游 API Key、Provider 与费用概览</p><div class="grid"><div class="card"><div class="muted">任务总数</div><strong id="taskCount">-</strong></div><div class="card"><div class="muted">运行中</div><strong id="running">-</strong></div><div class="card"><div class="muted">累计费用</div><strong id="cost">-</strong></div></div><section><h2>Provider 费用</h2><table><thead><tr><th>Provider</th><th>任务数</th><th>累计费用</th></tr></thead><tbody id="providerCosts"></tbody></table></section><section><h2>任务</h2><button onclick="loadTasks()">刷新</button><table><thead><tr><th>ID</th><th>Session</th><th>Provider</th><th>状态</th><th>费用</th><th>创建时间</th><th></th></tr></thead><tbody id="tasks"></tbody></table></section><section><h2>API Keys</h2><form onsubmit="createKey(event)"><input id="keyName" placeholder="Key 名称" required> <button>生成 Key</button></form><p id="newKey" class="key"></p><table><thead><tr><th>名称</th><th>前缀</th><th>状态</th><th>创建时间</th><th></th></tr></thead><tbody id="keys"></tbody></table></section><script>
const api=(u,o)=>fetch(u,{headers:{'Content-Type':'application/json'},...o}).then(async r=>{let x=await r.json();if(!r.ok)throw Error(x.detail||r.status);return x});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function load(){let [c,k]=await Promise.all([api('/admin/api/costs'),api('/admin/api/keys')]);taskCount.textContent=c.task_count;running.textContent=c.running_tasks;cost.textContent=Number(c.total_cost).toFixed(6);providerCosts.innerHTML=c.by_provider.map(x=>`<tr><td>${esc(x.provider)}</td><td>${x.tasks}</td><td>${Number(x.cost).toFixed(6)}</td></tr>`).join('');keys.innerHTML=k.items.map(x=>`<tr><td>${esc(x.name)}</td><td>${esc(x.prefix)}…</td><td>${x.active?'有效':'已撤销'}</td><td>${esc(x.created_at)}</td><td>${x.active?`<button class="danger" onclick="revoke('${x.id}')">撤销</button>`:''}</td></tr>`).join('');await loadTasks()}
async function loadTasks(){let x=await api('/admin/api/tasks');tasks.innerHTML=x.items.map(t=>`<tr><td class="key">${t.id.slice(0,12)}…</td><td class="key">${t.session_id.slice(0,12)}…</td><td>${esc(t.provider)}</td><td>${t.status}</td><td>${t.cost}</td><td>${t.created_at||''}</td><td>${t.status==='running'?`<button class="danger" onclick="interrupt('${t.id}')">中断</button>`:''}</td></tr>`).join('')}
async function createKey(e){e.preventDefault();let x=await api('/admin/api/keys',{method:'POST',body:JSON.stringify({name:keyName.value})});newKey.textContent='新 Key（仅显示一次）：'+x.key;keyName.value='';load()}
async function revoke(id){if(confirm('确认撤销？')){await api('/admin/api/keys/'+id,{method:'DELETE'});load()}}
async function interrupt(id){await api('/admin/api/tasks/'+id+'/interrupt',{method:'POST'});load()}
load().catch(e=>alert(e.message));
</script></body></html>'''

LOGIN_HTML = r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>管理台登录</title><style>body{font-family:sans-serif;max-width:420px;margin:15vh auto;padding:24px}input,button{box-sizing:border-box;width:100%;padding:12px;margin:8px 0}</style></head><body><h1>Agent Proxy 管理台</h1><p>请输入 ADMIN_TOKEN。</p><form method="post" action="/admin/login"><input type="password" name="token" required autofocus><button>登录</button></form></body></html>'''
