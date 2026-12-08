from __future__ import annotations

from typing import Any

import httpx

from .base import ProviderError, ProviderResponse, ProviderStream


def _request_headers(response: httpx.Response) -> dict[str, str]:
    request_id = response.headers.get("x-request-id")
    return {"X-Request-Id": request_id} if request_id else {}


def _payload(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return {"error": {"code": "InvalidUpstreamResponse", "message": response.text[:1000], "retryable": False}}


def _extract_id(payload: Any) -> str | None:
    if isinstance(payload, list):
        for item in payload:
            found = _extract_id(item)
            if found: return found
    if isinstance(payload, dict):
        for key in ("id", "session_id", "event_id", "task_id"):
            if isinstance(payload.get(key), str): return payload[key]
        for key in ("data", "session", "event", "task"):
            found = _extract_id(payload.get(key))
            if found: return found
    return None


class VolcengineProvider:
    name = "volcengine"

    def __init__(self, base_url: str, api_key: str, timeout: float, default_cost: float = 0.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.default_cost = default_cost

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}

    async def _request(self, method: str, path: str, *, body: Any = None, params: Any = None) -> ProviderResponse:
        try:
            async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout) as client:
                response = await client.request(method, path, json=body, params=params, headers=self.headers)
        except httpx.HTTPError as exc:
            raise ProviderError(502, {"error": {"code": "ProviderUnavailable", "message": "ModelArk provider unavailable", "retryable": True}}) from exc
        payload = _payload(response)
        return ProviderResponse(response.status_code, payload, _request_headers(response), resource_id=_extract_id(payload))

    async def create_session(self, body: dict[str, Any]) -> ProviderResponse:
        return await self._request("POST", "/sessions", body=body)

    async def get_session(self, provider_session_id: str) -> ProviderResponse:
        return await self._request("GET", f"/sessions/{provider_session_id}")

    async def submit_events(self, provider_session_id: str, body: dict[str, Any]) -> ProviderResponse:
        return await self._request("POST", f"/sessions/{provider_session_id}/events", body=body)

    async def list_events(self, provider_session_id: str, params: list[tuple[str, str]]) -> ProviderResponse:
        return await self._request("GET", f"/sessions/{provider_session_id}/events", params=params)

    async def stream_events(self, provider_session_id: str, params: list[tuple[str, str]]) -> ProviderStream:
        client = httpx.AsyncClient(base_url=self.base_url, timeout=None)
        request = client.build_request(
            "GET",
            f"/sessions/{provider_session_id}/events/stream",
            params=params,
            headers={**self.headers, "Accept": "text/event-stream"},
        )
        try:
            response = await client.send(request, stream=True)
        except httpx.HTTPError as exc:
            await client.aclose()
            raise ProviderError(502, {"error": {"code": "ProviderUnavailable", "message": "ModelArk stream unavailable", "retryable": True}}) from exc
        if response.is_error:
            await response.aread()
            payload = _payload(response)
            headers = _request_headers(response)
            await response.aclose()
            await client.aclose()
            raise ProviderError(response.status_code, payload, headers)

        async def close() -> None:
            await response.aclose()
            await client.aclose()

        return ProviderStream(response.aiter_raw(), close, response.status_code, _request_headers(response))

    async def terminate_session(self, provider_session_id: str) -> ProviderResponse:
        return await self._request("DELETE", f"/sessions/{provider_session_id}")
