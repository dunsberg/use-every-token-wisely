"""Antigravity usage provider — reads Gemini quota from the local Antigravity
language server (the same data its usage popover shows).

Antigravity spawns a ``language_server.exe`` that listens on a localhost port
advertised in ``~/.gemini/antigravity/daemon/hub_<port>.json`` (port + CSRF
token, rewritten on every launch). The server speaks the connect protocol and
accepts JSON bodies, so we can call it directly with ``urllib``:

  POST http://127.0.0.1:<httpPort>/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary
       x-antigravity-csrf-token: <csrfToken>

The response contains per-model-group buckets (``gemini-5h`` / ``gemini-weekly``
and a third-party group) with ``remainingFraction`` (0-1) and ``resetTime``.
``GetUserStatus`` supplies the plan name and remaining prompt/flow credits.

Limitation: this needs Antigravity to be running (stale hub files are skipped).
Everything stays on localhost — no credentials leave the machine.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

from .base import BaseProvider, UsageData, WindowStats, parse_iso_timestamp

#: Language-server connect service prefix shared by all method calls.
LS_SERVICE = "exa.language_server_pb.LanguageServerService"

#: Local request timeout — the server is on localhost, so this stays short.
LS_TIMEOUT = 4


def _daemon_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity" / "daemon"


class AntigravityProvider(BaseProvider):
    """Reads Gemini quota from the local Antigravity language server."""

    # Budgets are nominal — Antigravity reports a remaining fraction, not totals.
    default_budget_5h = 100
    default_budget_7d = 100

    def _ls_call(self, method: str, body: dict | None = None) -> dict | None:
        """POST one connect-JSON call, trying every hub file newest-first.

        Hub files accumulate stale entries from previous launches, so any
        request error just moves on to the next candidate.
        """
        try:
            hubs = sorted(
                _daemon_dir().glob("hub_*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return None
        payload = json.dumps(body or {}).encode("utf-8")
        for hub in hubs:
            try:
                cfg = json.loads(hub.read_text(encoding="utf-8"))
                port = cfg.get("httpPort")
                csrf = cfg.get("csrfToken")
            except (json.JSONDecodeError, OSError):
                continue
            if not port or not csrf:
                continue
            url = f"http://127.0.0.1:{port}/{LS_SERVICE}/{method}"
            req = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "x-antigravity-csrf-token": csrf,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=LS_TIMEOUT) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError):
                continue
        return None

    @staticmethod
    def _bucket_to_window(bucket: dict, label: str) -> WindowStats | None:
        """Map one quota bucket to a WindowStats (``percent`` = used percent)."""
        window = bucket.get("window")
        if window == "5h":
            natural = "5h"
        elif window == "weekly":
            natural = "7d"
        else:
            return None
        frac = bucket.get("remainingFraction")
        try:
            remaining = round(float(frac) * 100, 1) if frac is not None else 100.0
        except (TypeError, ValueError):
            remaining = 100.0
        used = max(0.0, min(100.0, 100.0 - remaining))
        return WindowStats(
            label=label or natural,
            percent=used,
            budget=100,
            used=int(round(used)),
            reset_at=parse_iso_timestamp(bucket.get("resetTime", "")),
            is_real_limit=True,
        )

    def fetch(self) -> UsageData:
        data = UsageData(service="Antigravity", model="Gemini")

        quota = self._ls_call("RetrieveUserQuotaSummary")
        if not quota:
            data.available = False
            data.error = "Cannot reach Antigravity — is it running?"
            return data

        groups = (quota.get("response") or {}).get("groups") or []

        # The Gemini group drives the main 5h / 7d bars; every other group
        # (e.g. "Claude and GPT models") becomes an extra row prefixed with
        # the group's model initials (CG — no "&", QLabel eats it), or 3P.
        main_group = None
        extras: list[WindowStats] = []
        for group in groups:
            name = (group.get("displayName") or "").lower()
            buckets = group.get("buckets") or []
            if main_group is None and ("gemini" in name or not extras):
                main_group = buckets
                continue
            prefix = "CG" if ("claude" in name and "gpt" in name) else "3P"
            for bucket in buckets:
                ws = self._bucket_to_window(bucket, "")
                if ws is not None:
                    # "5h"/"7d" → "CG5"/"CG7": short enough for the uniform
                    # label slot, keeps the CG group readable.
                    ws.label = f"{prefix}{ws.label[:-1]}"
                    extras.append(ws)

        for bucket in main_group or []:
            ws = self._bucket_to_window(bucket, "")
            if ws is None:
                continue
            if ws.label == "5h" and data.window_5h.reset_at is None:
                data.window_5h = ws
            elif ws.label == "7d" and data.window_7d.reset_at is None:
                data.window_7d = ws
        # 5h row first, then 7d, matching the fixed slots above.
        data.extra_windows = sorted(
            extras, key=lambda w: 0 if w.label.endswith(("5h", "5")) else 1
        )

        # Plan name + remaining monthly credits come from the status call.
        status = self._ls_call("GetUserStatus") or {}
        user = status.get("userStatus") or {}
        plan_status = user.get("planStatus") or {}
        plan_info = plan_status.get("planInfo") or {}
        data.plan_type = plan_info.get("planName") or ""
        prompt = plan_status.get("availablePromptCredits")
        flow = plan_status.get("availableFlowCredits")
        if prompt is not None and flow is not None:
            data.credits = f"{prompt} prompt · {flow} flow"

        return data
