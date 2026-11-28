"""LINE Messaging API: signature check and replies."""
import base64
import hashlib
import hmac

import httpx

REPLY_URL = "https://api.line.me/v2/bot/message/reply"


def valid_signature(channel_secret: str, body: bytes, signature: str) -> bool:
    if not channel_secret:
        return False
    digest = hmac.new(channel_secret.encode(), body, hashlib.sha256).digest()
    return hmac.compare_digest(base64.b64encode(digest), (signature or "").encode())


class LineClient:
    def __init__(self, access_token: str, client: httpx.Client | None = None):
        self.access_token = access_token
        self.client = client or httpx.Client(timeout=10)

    def reply(self, reply_token: str, text: str) -> None:
        response = self.client.post(
            REPLY_URL, headers={"Authorization": f"Bearer {self.access_token}"},
            json={"replyToken": reply_token, "messages": [{"type": "text", "text": text[:5000]}]})
        response.raise_for_status()
