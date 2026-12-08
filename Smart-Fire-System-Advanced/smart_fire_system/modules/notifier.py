"""Alert delivery: Telegram, e-mail, SMS (Twilio), generic webhook and an ESP32 siren node.

* Every channel is optional and configured through **environment variables** (see
  ``config.py``) - no secret is ever stored in the code or the repository.
* A channel that is not configured reports ``skipped`` and never raises.
* :class:`AlertManager` decides WHEN to send (new fire room, periodic reminder, all-clear),
  applies a cool-down so a flickering sensor cannot spam people, and sends in background
  threads so a slow network never freezes the dashboard.

Only the Python standard library is used (``urllib``, ``smtplib``).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import smtplib
import threading
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from typing import Mapping, Sequence

import config
from modules.alerts import FireAlert

log = logging.getLogger("smart_fire.notifier")


@dataclass(frozen=True)
class DeliveryResult:
    channel: str
    status: str            # "sent" | "failed" | "skipped"
    detail: str = ""
    timestamp: datetime | None = None

    @property
    def ok(self) -> bool:
        return self.status == "sent"


# --------------------------------------------------------------------------
# Channels
# --------------------------------------------------------------------------
class AlertChannel(ABC):
    """One way of delivering the alert message."""

    name = "channel"

    @property
    @abstractmethod
    def configured(self) -> bool:
        """True when all settings needed to send are present."""

    @abstractmethod
    def _deliver(self, alert: FireAlert, message: str) -> str:
        """Send the message. Return a short detail text; raise on failure."""

    def send(self, alert: FireAlert, message: str) -> DeliveryResult:
        now = datetime.now()
        if not self.configured:
            return DeliveryResult(self.name, "skipped", "not configured", now)
        try:
            return DeliveryResult(self.name, "sent", self._deliver(alert, message), now)
        except Exception as exc:  # noqa: BLE001 - one broken channel must never stop the others
            log.warning("channel %s failed: %s", self.name, exc)
            return DeliveryResult(self.name, "failed", f"{type(exc).__name__}: {exc}", now)


def _http(url: str, data: bytes | None = None, headers: Mapping[str, str] | None = None) -> str:
    req = urllib.request.Request(url, data=data, headers=dict(headers or {}))
    with urllib.request.urlopen(req, timeout=config.ALERT_HTTP_TIMEOUT_S) as resp:  # noqa: S310
        return f"HTTP {resp.status}"


class DashboardChannel(AlertChannel):
    """The dashboard itself renders the message; nothing to send."""

    name = "dashboard"
    configured = True

    def _deliver(self, alert: FireAlert, message: str) -> str:
        return "shown on dashboard"


class TelegramChannel(AlertChannel):
    name = "telegram"

    def __init__(self, token: str = "", chat_id: str = "") -> None:
        self.token, self.chat_id = token, chat_id

    @property
    def configured(self) -> bool:
        return bool(self.token and self.chat_id)

    def _deliver(self, alert: FireAlert, message: str) -> str:
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        body = urllib.parse.urlencode({"chat_id": self.chat_id, "text": message}).encode()
        return _http(url, body)


class EmailChannel(AlertChannel):
    name = "email"

    def __init__(self, host="", port=587, user="", password="", sender="", recipients: Sequence[str] = ()) -> None:
        self.host, self.port, self.user, self.password = host, int(port), user, password
        self.sender, self.recipients = sender, list(recipients)

    @property
    def configured(self) -> bool:
        return bool(self.host and self.sender and self.recipients)

    def _deliver(self, alert: FireAlert, message: str) -> str:
        msg = EmailMessage()
        msg["Subject"] = "FIRE ALERT" if alert.active else "Fire system notice"
        msg["From"], msg["To"] = self.sender, ", ".join(self.recipients)
        msg.set_content(message)
        with smtplib.SMTP(self.host, self.port, timeout=config.ALERT_HTTP_TIMEOUT_S) as smtp:
            smtp.starttls()
            if self.user:
                smtp.login(self.user, self.password)
            smtp.send_message(msg)
        return f"mailed {len(self.recipients)} recipient(s)"


class SmsChannel(AlertChannel):
    """SMS through the Twilio REST API."""

    name = "sms"

    def __init__(self, sid="", token="", sender="", to: Sequence[str] = ()) -> None:
        self.sid, self.token, self.sender, self.to = sid, token, sender, list(to)

    @property
    def configured(self) -> bool:
        return bool(self.sid and self.token and self.sender and self.to)

    def _deliver(self, alert: FireAlert, message: str) -> str:
        url = f"https://api.twilio.com/2010-04-01/Accounts/{self.sid}/Messages.json"
        auth = base64.b64encode(f"{self.sid}:{self.token}".encode()).decode()
        for number in self.to:
            body = urllib.parse.urlencode({"From": self.sender, "To": number, "Body": message[:1500]}).encode()
            _http(url, body, {"Authorization": f"Basic {auth}"})
        return f"texted {len(self.to)} number(s)"


class WebhookChannel(AlertChannel):
    """POST a JSON document (works with Slack/Discord-style webhooks and custom servers)."""

    name = "webhook"

    def __init__(self, url: str = "") -> None:
        self.url = url

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def _deliver(self, alert: FireAlert, message: str) -> str:
        payload = {
            "text": message,
            "active": alert.active,
            "locations": alert.location_names,
            "sensors": alert.sensor_ids,
            "recommended_exits": alert.recommended_exits,
            "route_status": alert.route_status,
        }
        return _http(self.url, json.dumps(payload).encode(), {"Content-Type": "application/json"})


class Esp32SirenChannel(AlertChannel):
    """Tell a remote ESP32 node (siren / strobe / relay) to switch on or off.

    The ESP32 is expected to serve ``GET /alarm?state=1`` and ``GET /alarm?state=0``.
    """

    name = "esp32-siren"

    def __init__(self, base_url: str = "") -> None:
        self.base_url = base_url.rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.base_url)

    def _deliver(self, alert: FireAlert, message: str) -> str:
        return _http(f"{self.base_url}/alarm?state={1 if alert.active else 0}")


def channels_from_env(env: Mapping[str, str] | None = None) -> list[AlertChannel]:
    """Build every channel from environment variables (unconfigured ones simply skip)."""
    e = env if env is not None else os.environ
    split = lambda v: [x.strip() for x in v.split(",") if x.strip()]  # noqa: E731
    return [
        DashboardChannel(),
        TelegramChannel(e.get("FIRE_TELEGRAM_TOKEN", ""), e.get("FIRE_TELEGRAM_CHAT_ID", "")),
        EmailChannel(e.get("FIRE_SMTP_HOST", ""), e.get("FIRE_SMTP_PORT", "587"), e.get("FIRE_SMTP_USER", ""),
                     e.get("FIRE_SMTP_PASSWORD", ""), e.get("FIRE_EMAIL_FROM", ""), split(e.get("FIRE_EMAIL_TO", ""))),
        SmsChannel(e.get("FIRE_TWILIO_SID", ""), e.get("FIRE_TWILIO_TOKEN", ""), e.get("FIRE_TWILIO_FROM", ""),
                   split(e.get("FIRE_SMS_TO", ""))),
        WebhookChannel(e.get("FIRE_WEBHOOK_URL", "")),
        Esp32SirenChannel(e.get("FIRE_ESP32_URL", "")),
    ]


def dispatch_alert(alert: FireAlert, message: str, channels: Sequence[AlertChannel]) -> list[DeliveryResult]:
    """Send one alert through every channel. A failing channel never blocks the others."""
    return [ch.send(alert, message) for ch in channels]


# --------------------------------------------------------------------------
# When to send
# --------------------------------------------------------------------------
class AlertManager:
    """Decides when an alert is sent and keeps the delivery history.

    Sends when
      * a room that was not on fire before starts burning   ("new fire"),
      * the fire is still active after ``ALERT_REPEAT_S``   ("reminder"),
      * all fires are cleared                                ("all clear").
    Messages are never closer together than ``ALERT_COOLDOWN_S``.
    """

    def __init__(self, cooldown_s: float = config.ALERT_COOLDOWN_S, repeat_s: float = config.ALERT_REPEAT_S) -> None:
        self.cooldown_s, self.repeat_s = cooldown_s, repeat_s
        self._known: frozenset[str] = frozenset()
        self._last_sent: datetime | None = None
        self._lock = threading.Lock()
        self.history: list[DeliveryResult] = []          # newest last

    def process(
        self,
        alert: FireAlert,
        message: str,
        channels: Sequence[AlertChannel],
        now: datetime | None = None,
        background: bool = True,
    ) -> str | None:
        """Call on every refresh. Returns the reason ("new fire" ...) if a send was started."""
        now = now or datetime.now()
        current = frozenset(alert.location_names) if alert.active else frozenset()
        reason = None
        if current - self._known:
            reason = "new fire"
        elif not current and self._known:
            reason = "all clear"
        elif current and self._last_sent and (now - self._last_sent).total_seconds() >= self.repeat_s:
            reason = "reminder"

        if reason is None:
            self._known = current
            return None
        if self._last_sent and (now - self._last_sent).total_seconds() < self.cooldown_s and reason != "all clear":
            return None                                   # cool-down: try again on a later refresh
        self._known = current
        self._last_sent = now
        text = message if reason != "all clear" else "✅ ALL CLEAR - all fire sensors are back to normal."
        self._send(alert, text, channels, background)
        return reason

    def send_test(self, channels: Sequence[AlertChannel], background: bool = False) -> None:
        test = FireAlert(active=False)
        self._send(test, "🔔 Test message from the Smart Fire System.", channels, background)

    def _send(self, alert: FireAlert, text: str, channels: Sequence[AlertChannel], background: bool) -> None:
        def work() -> None:
            results = dispatch_alert(alert, text, [c for c in channels if c.name != "dashboard"])
            with self._lock:
                self.history.extend(results)
                del self.history[:-200]
        if background:
            threading.Thread(target=work, daemon=True).start()
        else:
            work()

    def recent(self, n: int = 12) -> list[DeliveryResult]:
        with self._lock:
            return list(self.history[-n:][::-1])
