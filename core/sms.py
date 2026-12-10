"""Sending text messages (used for password-reset codes).

SMS_BACKEND (environment variable, default "console"):
  console   – print the message in the server terminal (development)
  semaphore – send through https://semaphore.co (set SEMAPHORE_API_KEY, optional SEMAPHORE_SENDER)
  locmem    – keep messages in `core.sms.outbox` (used by the tests)
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)
outbox = []  # filled only by the locmem backend


def send_sms(number: str, text: str) -> bool:
    backend = getattr(settings, "SMS_BACKEND", "console")
    if backend == "locmem":
        outbox.append({"to": number, "text": text})
        return True
    if backend == "semaphore":
        return _send_semaphore(number, text)
    print(f"\n[SMS to {number}] {text}\n")  # console backend
    logger.info("SMS to %s: %s", number, text)
    return True


def _send_semaphore(number: str, text: str) -> bool:
    key = getattr(settings, "SEMAPHORE_API_KEY", "")
    if not key:
        logger.error("SMS_BACKEND=semaphore but SEMAPHORE_API_KEY is empty")
        return False
    payload = {"apikey": key, "number": number, "message": text}
    sender = getattr(settings, "SEMAPHORE_SENDER", "")
    if sender:
        payload["sendername"] = sender
    request = urllib.request.Request(
        "https://api.semaphore.co/api/v4/messages",
        data=urllib.parse.urlencode(payload).encode(),
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            json.loads(response.read().decode() or "[]")
        return True
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        logger.error("Semaphore SMS failed: %s", exc)
        return False
