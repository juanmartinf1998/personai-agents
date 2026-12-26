"""Image proxy for miniature pictures.

Some sites refuse to show their pictures inside another page (hotlink protection, cross-origin rules, missing
referrer). So the server fetches the picture itself and hands it to the app from its own address.

Only URLs the server signed itself can be fetched (HMAC), so the endpoint can't be used to reach arbitrary
addresses, and private/local network addresses are always refused.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import socket
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

MAX_IMAGE_BYTES = 8 * 1024 * 1024
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0 Safari/537.36")


class ImageProxy:
    def __init__(self, secret: bytes, prefix: str = "/api/img", client: httpx.Client | None = None) -> None:
        self.secret = secret
        self.prefix = prefix
        self.client = client or httpx.Client(timeout=10, headers={"User-Agent": BROWSER_UA})

    def sign(self, url: str) -> str:
        return hmac.new(self.secret, url.encode(), hashlib.sha256).hexdigest()[:32]

    def link(self, url: str) -> str:
        return f"{self.prefix}?u={quote(url, safe='')}&s={self.sign(url)}"

    def rewrite(self, obj: Any) -> Any:
        """Replaces every "image": "https://…" in a result with the proxied address (in place)."""
        if isinstance(obj, dict):
            for key, value in obj.items():
                if key == "image" and isinstance(value, str) and value.startswith(("http://", "https://")):
                    obj[key] = self.link(value)
                else:
                    self.rewrite(value)
        elif isinstance(obj, list):
            for item in obj:
                self.rewrite(item)
        return obj

    def valid(self, url: str, signature: str) -> bool:
        return hmac.compare_digest(self.sign(url), signature or "")

    @staticmethod
    def public_host(url: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return False
        try:
            infos = socket.getaddrinfo(parts.hostname, None)
        except OSError:
            return False
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True

    def fetch(self, url: str) -> tuple[bytes, str] | None:
        """Downloads the picture. None if it isn't a public image or is too big."""
        for _ in range(4):  # follows redirects by hand so every hop is checked
            if not self.public_host(url):
                return None
            host = urlsplit(url).hostname or ""
            headers = {"Accept": "image/avif,image/webp,image/*,*/*;q=0.8", "Referer": f"https://{host}/"}
            try:
                with self.client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                        url = str(resp.url.join(resp.headers["location"]))
                        continue
                    kind = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                    if resp.status_code >= 400 or not kind.startswith("image/") or kind == "image/svg+xml":
                        return None
                    data = b""
                    for chunk in resp.iter_bytes():
                        data += chunk
                        if len(data) > MAX_IMAGE_BYTES:
                            return None
                    return data, kind
            except httpx.HTTPError:
                return None
        return None
