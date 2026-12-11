# Cloud Agent Protocol Adapter

这是一个可运行的 FastAPI 服务，对外兼容 BytePlus ModelArk / 火山方舟的 Knowledge Video API，对内通过 Provider Adapter 转发到 BytePlus、火山或其他云 Agent。国际版默认端点参考 [BytePlus Knowledge Video API](https://docs.byteplus.com/en/docs/modelark/knowledge-video-api-guide)。当前内置 SQLite，持久化层通过 `Storage` Protocol 隔离，后续增加 MySQL/PostgreSQL 时只需实现同一接口并替换 `storage` 工厂，不需要改 API 路由。

## 功能

- `POST /sessions`：创建会话并把上游 Session ID 映射成代理自己的 ID。
- `GET /sessions`：按当前下游 Key 列出本地历史 Session，供客户端恢复会话。
- `GET /sessions/{session_id}`：查询上游 Session 当前状态，并保持代理 Session ID 映射。
- `POST /sessions/{session_id}/events`：转发消息；支持 `interact` 分享 Token。
- `GET /sessions/{session_id}/events/stream`：原样透传 `text/event-stream`，支持 `?share_token=...` 或 `Authorization: Bearer sh_...`。
- `GET /sessions/{session_id}/events`：转发上游历史查询及分页/过滤参数。
- `POST /sessions/{session_id}/share`：生成 `view` / `interact` 分享 Token。
- `/admin`：管理台，支持查看任务、筛选状态、中断任务、生成/撤销下游 Key、查看累计费用和按日费用。中断会按官方协议删除对应上游 Session。
- `/client`：内置浏览器 Agent 客户端，只需填写系统签发的下游 Key；左侧可恢复历史 Session，中间为固定输入区和独立滚动的消息区，右侧归集 Agent 的中间产物与最终产物。SSE 支持直接事件、包装事件、增量消息及断线重连，并用状态/历史轮询补偿；同时支持选项按钮、媒体预览和重复日志原位累计。运行中仍可继续向同一 Session 提交消息。[client.html](app/static/client.html) 也可作为单文件直接打开。
- `GET /health`：健康检查。
- Provider：国际版默认 `byteplus`，并保留 `volcengine` 兼容别名；可通过 `X-Agent-Provider` 按 Session 选择其他 adapter。`GET /providers` 向已鉴权客户端提供可选引擎列表，内置 HTML 会自动渲染为下拉框。新 adapter 的契约和示例见 [docs/provider-adapters.md](docs/provider-adapters.md)。

同一 BytePlus 协议下的多个账户无需开发 adapter：用 `BYTEPLUS_PROVIDER_NAME` 命名主账户，再用 `BYTEPLUS_PROVIDER_INSTANCES=名称=环境变量前缀` 注册额外账户。每个 Session 创建时选择一个账户，后续请求固定使用该账户。完整示例见 [Provider 接入文档](docs/provider-adapters.md)。

任务以本地记录为准。事件提交成功后为 `running`；官方知识视频协议没有统一的成功事件，失败状态会根据 `session.status_idle + retries_exhausted` 更新。费用优先读取上游可能返回的 `usage.cost`、`usage.total_cost` 或 `cost`；官方 Session API 当前不承诺返回账单金额，因此可用 `TASK_DEFAULT_COST` 配置每个已受理任务的固定估算费用。管理台费用用于代理侧归集，不代替 BytePlus 正式账单。

## 启动

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 编辑 .env，至少设置 ADMIN_TOKEN、BYTEPLUS_API_KEY，并确认项目实际区域端点
set -a; source .env; set +a
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

云端 Docker Compose 部署、完整包/Commit 增量包上传方式见 [docs/docker-compose-deploy.md](docs/docker-compose-deploy.md)。

默认数据库是 `./data/proxy.db`。也可以指定绝对路径：

```bash
DATABASE_URL=sqlite:////var/lib/agent-proxy/proxy.db
```

目前若 `DATABASE_URL` 不是 `sqlite:///...`，服务会明确报错，而不是悄悄把数据写到别处。这是为后续接入 MySQL 的安全边界；新增 `MySQLStorage` 后在应用启动时按 URL scheme 选择实现即可。

## Key 管理

生产环境建议不在 `DOWNSTREAM_API_KEYS` 中长期保存明文，而是第一次启动时通过管理台生成：

```bash
curl -sS -X POST http://127.0.0.1:8000/admin/api/keys \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"name":"my-client"}'
```

响应中的 `key` 只显示这一次。服务数据库只保存 SHA-256 哈希和前缀，不保存下游 Key 明文。浏览器打开 `http://127.0.0.1:8000/admin` 后输入 `ADMIN_TOKEN` 登录；Token 通过 POST 提交，登录后使用 HttpOnly Cookie 调用管理接口。

## 持久化调用日志

服务使用 Loguru 输出控制台日志，并把结构化 JSONL 审计日志写入 `LOG_DIR`。Docker 默认路径是 `/app/data/logs/agent-proxy.jsonl`，位于 `agent-data` 命名卷中。日志按 `LOG_ROTATION` 轮转并压缩，且不会自动删除历史文件。

日志保留代理 request ID、上游 request ID、代理/上游 Session ID、Provider、任务 ID、HTTP 状态和耗时，不记录 Authorization、API Key、请求正文、消息正文或带签名的 URL。`X-Request-Id` 是代理请求 ID，`X-Upstream-Request-Id` 是云厂商返回的请求 ID。

```bash
docker compose exec agent-proxy ls -lh /app/data/logs
docker compose exec agent-proxy tail -n 50 /app/data/logs/agent-proxy.jsonl
```

日志不会自动删除，因此会持续占用磁盘空间，应监控 Docker 卷容量。不要执行 `docker compose down -v`，否则日志和 SQLite 数据会一起被删除。

## 导出 SQLite Session

内置只读工具默认导出 Session 元数据、任务汇总和费用，不导出 API Key、请求正文或响应正文：

```bash
# JSONL，输出到当前主机
docker compose exec -T agent-proxy \
  python -m app.tools.export_sessions --include-tasks > sessions.jsonl

# CSV
docker compose exec -T agent-proxy \
  python -m app.tools.export_sessions --format csv > sessions.csv

# 指定 Session 或时间范围
docker compose exec -T agent-proxy python -m app.tools.export_sessions \
  --session-id '<proxy-session-id>' \
  --since '2026-12-01T00:00:00+00:00' \
  --format json
```

## 查询已完成任务与 Session 用量

服务端只读工具会从 SQLite 解析代理 Session 与上游 Session 的映射。`list` 不访问云端；`usage` 使用服务端环境中的 `BYTEPLUS_API_KEY` 调用 Provider 的 Session 详情接口，不输出密钥或消息正文。

```bash
# 列出本地任务
docker compose exec -T agent-proxy \
  python -m app.tools.session_usage list

# 只看已经结束的任务，输出 JSON
docker compose exec -T agent-proxy \
  python -m app.tools.session_usage --format json list --completed

# 用代理 Session ID 查询累计 Token、缓存、运行时长、工具和模型信息
docker compose exec -T agent-proxy \
  python -m app.tools.session_usage usage --session-id '<proxy-session-id>'

# 也可以从本地 Task ID 反查所属 Session
docker compose exec -T agent-proxy \
  python -m app.tools.session_usage usage --task-id '<task-id>'

# usage/agent 为空时，临时输出上游 Session 响应用于核对字段结构
docker compose exec -T agent-proxy \
  python -m app.tools.session_usage usage --task-id '<task-id>' --include-raw
```

BytePlus `GET /sessions/{id}` 返回的是 Session 累计 usage，不是单轮增量。标准响应提供总输入/输出 Token、缓存 Token、`active_seconds` 和工具请求次数，但通常只提供绑定的 Agent ID，不保证提供各模型的 Token 拆分。工具仅在上游明确返回 `model_usage`、`by_model` 等模型级字段时填充 `model_breakdown`；否则返回 `model_breakdown_available: false`，不会猜测模型费用构成。若 Provider 完全不返回 `usage`，`usage_available` 为 `false`，Token 和运行秒数为 `null`，表示数据不可用而不是真实消耗为零。

## 示例请求

```bash
export PROXY_KEY='ak_xxx'

curl -sS http://127.0.0.1:8000/sessions \
  -H "Authorization: Bearer $PROXY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"scene":"knowledge-video","title":"demo"}'

curl -sS -X POST http://127.0.0.1:8000/sessions/<proxy-session-id>/events \
  -H "Authorization: Bearer $PROXY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"events":[{"type":"user.message","content":[{"type":"text","text":"做一条中文科普视频"}]}]}'

curl -N http://127.0.0.1:8000/sessions/<proxy-session-id>/events/stream \
  -H "Authorization: Bearer $PROXY_KEY" \
  -H 'Accept: text/event-stream'
```

生成分享：

```bash
curl -sS -X POST http://127.0.0.1:8000/sessions/<proxy-session-id>/share \
  -H "Authorization: Bearer $PROXY_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"permission":"view","expires_in":86400}'

curl -N 'http://127.0.0.1:8000/sessions/<proxy-session-id>/events/stream?share_token=sh_xxx' \
  -H 'Accept: text/event-stream'
```

## 测试与检查

```bash
pytest -q
python3 -m py_compile app/*.py app/providers/*.py app/tools/*.py
```

服务不会把任何 provider 的密钥写入响应、日志或数据库。国际版优先读取 `BYTEPLUS_BASE_URL` / `BYTEPLUS_API_KEY`；旧的 `VOLCENGINE_BASE_URL` / `VOLCENGINE_API_KEY` 仍可使用。
