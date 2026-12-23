"""Real-time event broadcasting (WebSockets) and signed webhook dispatcher."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import urllib.request
from typing import Any

from fastapi import WebSocket

from app.core.models import Alert, Severity, WebhookTarget, utc_now_iso

logger = logging.getLogger(__name__)

_SEVERITY_RANK = {
    Severity.NORMAL: 0,
    Severity.WATCH: 1,
    Severity.WARNING: 2,
    Severity.CRITICAL: 3,
}


class EventHub:
    """In-memory pub/sub hub for live WebSocket clients."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    @property
    def connection_count(self) -> int:
        return len(self._connections)

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(websocket)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        message = json.dumps(
            {
                "type": event_type,
                "timestamp": utc_now_iso(),
                "payload": payload,
            }
        )
        async with self._lock:
            targets = list(self._connections)
        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(message)
            except Exception:
                stale.append(ws)
        if stale:
            async with self._lock:
                for ws in stale:
                    self._connections.discard(ws)


def sign_payload(secret: str, body: bytes) -> str:
    """Compute HMAC-SHA256 signature header for outgoing webhooks."""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class WebhookDispatcher:
    """Dispatches proactive alert payloads to configured HTTP webhook targets."""

    def __init__(self, timeout_seconds: float = 5.0) -> None:
        self.timeout_seconds = timeout_seconds

    def _post_sync(self, target: WebhookTarget, body: bytes) -> str:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "Sentinel-VAAS/0.1",
            "X-Sentinel-Event": "alert.triggered",
        }
        if target.secret:
            headers["X-Sentinel-Signature"] = sign_payload(target.secret, body)

        req = urllib.request.Request(
            target.url,
            data=body,
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
            return f"HTTP {resp.status}"

    async def dispatch_alert(
        self,
        alert: Alert,
        targets: list[WebhookTarget],
        on_result: Any = None,
    ) -> list[dict[str, str]]:
        """Send alert to all eligible enabled webhooks concurrently."""
        eligible = [
            t
            for t in targets
            if t.enabled
            and _SEVERITY_RANK.get(alert.severity, 0)
            >= _SEVERITY_RANK.get(t.min_severity, 0)
        ]
        if not eligible:
            return []

        body = json.dumps(
            {
                "event": "alert.triggered",
                "sent_at": utc_now_iso(),
                "alert": alert.model_dump(),
            }
        ).encode("utf-8")

        results: list[dict[str, str]] = []
        for target in eligible:
            try:
                status = await asyncio.to_thread(self._post_sync, target, body)
            except Exception as exc:
                status = f"ERROR: {type(exc).__name__}"
                logger.warning("Webhook %s (%s) failed: %s", target.id, target.url, exc)
            results.append({"webhook_id": target.id, "status": status})
            if on_result is not None:
                on_result(target.id, status, utc_now_iso())
        return results
