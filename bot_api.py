"""Small Zalo Bot HTTP boundary. No retries here, especially for sends.

Only methods verified in the existing official-Bot integration are exposed.
Provider bodies and exception strings must never escape this module.
"""
import json

API_BASE = "https://bot-api.zaloplatforms.com"


class BotAPIError(Exception):
    """Safe local category; never stores a provider body or token URL."""
    def __init__(self, code, *, retryable=False):
        self.code = code
        self.retryable = retryable
        super().__init__(f"Zalo Bot request failed ({code})")


async def call(token, method, payload=None, *, timeout=30):
    import aiohttp

    if method not in {"getMe", "deleteWebhook", "getUpdates", "sendMessage", "sendPhoto", "sendChatAction"}:
        raise BotAPIError("unsupported_method") from None
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{API_BASE}/bot{token}/{method}", json=payload or {},
                timeout=aiohttp.ClientTimeout(total=timeout), allow_redirects=False,
            ) as response:
                status = response.status
                if method == "getUpdates" and status == 408:
                    return {"ok": False, "error_code": 408}
                if not 200 <= status < 300:
                    raise BotAPIError(f"http_{status}", retryable=status == 429 or status >= 500)
                try:
                    data = json.loads(await response.text())
                except (ValueError, TypeError):
                    raise BotAPIError("invalid_response") from None
                if not isinstance(data, dict) or type(data.get("ok")) is not bool:
                    raise BotAPIError("invalid_response")
                if not data["ok"]:
                    code = data.get("error_code")
                    # Only numeric status codes are safe to surface.
                    code = int(code) if str(code).isdigit() and len(str(code)) <= 3 else 0
                    if method == "getUpdates" and code == 408:
                        return {"ok": False, "error_code": 408}
                    raise BotAPIError(f"api_{code}", retryable=code == 429 or code >= 500)
                return data
    except BotAPIError as exc:
        raise exc from None
    except Exception:
        raise BotAPIError("transport", retryable=True) from None
