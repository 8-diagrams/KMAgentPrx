# 接入新的云 Agent Provider

代理对外始终暴露火山兼容的 Session + Event + SSE 协议。云厂商差异收敛在 `AgentProvider`，API 路由、下游 Key、分享 Token、任务记录和管理台不感知厂商 SDK。

## 同协议的多个 BytePlus 账户

多个账户不需要编写 adapter。主账户通过 `BYTEPLUS_*` 配置，并用 `BYTEPLUS_PROVIDER_NAME` 指定客户端看到的名称；额外账户通过 `BYTEPLUS_PROVIDER_INSTANCES` 注册：

```dotenv
BYTEPLUS_PROVIDER_NAME=video-a
BYTEPLUS_BASE_URL=https://ark.ap-southeast.bytepluses.com/api/v3
BYTEPLUS_API_KEY=ark-account-a

BYTEPLUS_PROVIDER_INSTANCES=video-b=BYTEPLUS_VIDEO_B
BYTEPLUS_VIDEO_B_BASE_URL=https://ark.ap-southeast.bytepluses.com/api/v3
BYTEPLUS_VIDEO_B_API_KEY=ark-account-b

DEFAULT_AGENT_PROVIDER=video-a
```

`video-a`、`video-b` 是本系统的路由名称；`BYTEPLUS_VIDEO_B` 是读取环境变量时使用的前缀。可以继续用逗号追加账户，例如 `video-b=BYTEPLUS_VIDEO_B,marketing=BYTEPLUS_MARKETING`。API Key 只留在服务端，`GET /providers` 和 HTML 客户端仅返回路由名称。

## 路由规则

- 创建 Session 时可带 `X-Agent-Provider: provider-name`。
- `GET /providers` 使用下游 Key 鉴权，返回客户端可选择的 provider 名称和默认项；不会返回任何云端密钥。
- 未传时使用 `DEFAULT_AGENT_PROVIDER`。
- 选中的 provider 会写入 Session；后续事件、历史、SSE 和中断始终使用该 provider，不能中途切换。
- 不使用扩展头的老客户端仍按原方式工作。

## Adapter 契约

实现 [base.py](../app/providers/base.py) 中的六个动作：

```python
import json
import os
from typing import Any

from app.providers.base import ProviderError, ProviderResponse, ProviderStream


class ExampleCloudProvider:
    name = "example"
    default_cost = 0.0

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def create_session(self, body: dict[str, Any]) -> ProviderResponse:
        # 1. 把火山 create session 请求转换成厂商请求。
        cloud = await example_sdk.create_agent_thread(title=body.get("title"))
        # 2. 返回火山形状；resource_id 必须是真实云端 ID。
        return ProviderResponse(
            200,
            {"id": cloud.id, "type": "session", "status": "idle", "title": body.get("title")},
            resource_id=cloud.id,
        )

    async def get_session(self, provider_session_id: str) -> ProviderResponse:
        cloud = await example_sdk.get_agent_thread(provider_session_id)
        return ProviderResponse(200, {
            "id": cloud.id,
            "type": "session",
            "status": to_volc_session_status(cloud.status),
        }, resource_id=cloud.id)

    async def submit_events(self, provider_session_id: str, body: dict[str, Any]) -> ProviderResponse:
        # 从 body["events"][0] 读取火山 user.message，再转换为厂商消息。
        event = body["events"][0]
        cloud_task = await example_sdk.run(provider_session_id, convert_content(event["content"]))
        return ProviderResponse(
            200,
            {"data": [{"id": cloud_task.id, "type": "user.message", "content": None}]},
            resource_id=cloud_task.id,
            cost=cloud_task.cost,       # 可选；管理台会归集
            task_status="running",     # 可选：running/succeeded/failed/interrupted
        )

    async def list_events(self, provider_session_id: str, params: list[tuple[str, str]]) -> ProviderResponse:
        messages = await example_sdk.list_messages(provider_session_id)
        return ProviderResponse(200, {"data": [to_volc_event(item) for item in messages]})

    async def stream_events(self, provider_session_id: str, params: list[tuple[str, str]]) -> ProviderStream:
        stream = await example_sdk.open_stream(provider_session_id)

        async def volc_sse():
            async for cloud_event in stream:
                event = to_volc_event(cloud_event)
                # 必须输出合法 SSE bytes；data 内容使用 JSON。
                yield (f"id: {event['id']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n").encode()

        return ProviderStream(volc_sse(), stream.aclose)

    async def terminate_session(self, provider_session_id: str) -> ProviderResponse:
        await example_sdk.cancel(provider_session_id)
        return ProviderResponse(204, None)


def create_provider(settings):
    # 工厂是唯一加载入口；密钥只从服务端环境读取。
    return ExampleCloudProvider(os.environ["EXAMPLE_CLOUD_API_KEY"])
```

厂商调用失败时抛出火山形状的错误：

```python
raise ProviderError(429, {
    "error": {
        "code": "RateLimitExceeded",
        "message": "provider rate limit exceeded",
        "retryable": True,
    }
})
```

如果厂商没有 SSE，可以在 `stream_events` 内轮询厂商状态，并把新消息合成为 SSE。连接关闭时 `ProviderStream.close` 必须释放 SDK client、HTTP response 或后台任务。

## 注册与选择

建议把上述文件放在会被 Docker 镜像打包的 `app/providers/example.py`：

```bash
AGENT_PROVIDER_ADAPTERS=example=app.providers.example:create_provider
DEFAULT_AGENT_PROVIDER=example
```

同时注册多个 adapter：

```bash
AGENT_PROVIDER_ADAPTERS=example=app.providers.example:create_provider,other=app.providers.other:create_provider
DEFAULT_AGENT_PROVIDER=byteplus
```

按请求选择：

```bash
curl -X POST http://127.0.0.1:8000/sessions \
  -H "Authorization: Bearer $PROXY_KEY" \
  -H 'X-Agent-Provider: example' \
  -H 'Content-Type: application/json' \
  -d '{"scene":"knowledge-video","title":"demo"}'
```

`GET /health` 和 `GET /admin/api/providers` 会返回已加载 provider。若删除一个仍有历史 Session 使用的 adapter，该 Session 会返回 503，而不会错误地切到另一个云厂商。

内置 `client.html` 会自动调用 `GET /providers` 渲染下拉框，因此注册新的 adapter 后不需要再次修改前端。重启服务后，新引擎会自动出现在“新 Session 后端引擎”中。

## 适配时必须保持的火山语义

- 创建响应的根 `id` 表示 Session。
- 提交请求接受 `events` 数组，提交回执使用 `data` 数组。
- 历史和 SSE 的事件至少提供稳定的 `id`、`type`，时间字段应转换为 ISO 8601。
- SSE 每条消息以空行结束，心跳使用注释行；不要把厂商私有 reasoning、工具参数或密钥透传给下游。
- 厂商云端 ID 只保存在数据库中；对外路径和响应中的 Session ID 使用代理 ID。
- adapter 返回的 `cost` 应统一成部署方约定的币种；正式账单币种和汇率建议后续加入独立 billing 模块。
