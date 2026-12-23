"""Zero-dependency HTTP client for posting detections to Sentinel VAAS."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class SentinelClient:
    """Posts normalized frame detections to a running Sentinel VAAS instance."""

    def __init__(self, api_url: str, timeout_s: float = 5.0) -> None:
        self.api_url = api_url.rstrip("/")
        self.timeout_s = timeout_s

    def analyze_frame(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.api_url}/api/v1/frames/analyze"
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Sentinel-Edge-Ultralytics/0.1",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"Sentinel API returned HTTP {exc.code}: {detail}"
            ) from exc

    def health(self) -> dict[str, Any]:
        url = f"{self.api_url}/health"
        with urllib.request.urlopen(url, timeout=self.timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8"))
