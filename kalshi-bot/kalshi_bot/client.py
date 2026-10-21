"""Minimal Kalshi Trade API v2 client with RSA-PSS request signing.

Public market data needs no credentials. Portfolio and order endpoints need an
API key ID plus the RSA private key you download when creating the key.
"""

from __future__ import annotations

import base64
import time
import uuid
from typing import Iterator
from urllib.parse import urlparse

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

BASE_URLS = {
    "prod": "https://api.elections.kalshi.com/trade-api/v2",
    "demo": "https://demo-api.kalshi.co/trade-api/v2",
}


class KalshiError(RuntimeError):
    pass


class KalshiClient:
    def __init__(self, env: str = "prod", key_id: str | None = None,
                 private_key_pem: bytes | None = None, session: requests.Session | None = None,
                 timeout: float = 15.0):
        self.base_url = BASE_URLS[env]
        self._path_prefix = urlparse(self.base_url).path
        self.key_id = key_id
        self._key = (serialization.load_pem_private_key(private_key_pem, password=None)
                     if private_key_pem else None)
        self.session = session or requests.Session()
        self.timeout = timeout

    @property
    def authenticated(self) -> bool:
        return bool(self.key_id and self._key)

    def sign(self, method: str, path: str, ts_ms: str) -> str:
        """Signature over timestamp + METHOD + full path (no query string)."""
        msg = f"{ts_ms}{method.upper()}{path}".encode()
        sig = self._key.sign(
            msg,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256(),
        )
        return base64.b64encode(sig).decode()

    def _request(self, method: str, endpoint: str, *, params=None, json=None, auth=False) -> dict:
        headers = {"Accept": "application/json"}
        if auth:
            if not self.authenticated:
                raise KalshiError("This endpoint needs KALSHI_KEY_ID and a private key")
            ts = str(int(time.time() * 1000))
            headers.update({
                "KALSHI-ACCESS-KEY": self.key_id,
                "KALSHI-ACCESS-TIMESTAMP": ts,
                "KALSHI-ACCESS-SIGNATURE": self.sign(method, self._path_prefix + endpoint, ts),
            })
        for attempt in range(4):
            resp = self.session.request(method, self.base_url + endpoint, params=params, json=json,
                                        headers=headers, timeout=self.timeout)
            if resp.status_code == 429 or resp.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            if not resp.ok:
                raise KalshiError(f"{method} {endpoint} -> {resp.status_code}: {resp.text[:300]}")
            return resp.json()
        raise KalshiError(f"{method} {endpoint} kept failing with {resp.status_code}")

    # --- market data (public) ---

    def iter_markets(self, status: str = "open", max_pages: int = 20, page_size: int = 1000,
                     **filters) -> Iterator[dict]:
        cursor = None
        for _ in range(max_pages):
            params = {"status": status, "limit": page_size, **filters}
            if cursor:
                params["cursor"] = cursor
            data = self._request("GET", "/markets", params=params)
            yield from data.get("markets", [])
            cursor = data.get("cursor")
            if not cursor:
                return

    def get_market(self, ticker: str) -> dict:
        return self._request("GET", f"/markets/{ticker}")["market"]

    def get_orderbook(self, ticker: str) -> dict:
        return self._request("GET", f"/markets/{ticker}/orderbook")["orderbook"]

    # --- portfolio (authenticated) ---

    def get_balance_cents(self) -> int:
        return int(self._request("GET", "/portfolio/balance", auth=True)["balance"])

    def get_positions(self) -> dict:
        return self._request("GET", "/portfolio/positions", auth=True)

    def buy_limit_ioc(self, ticker: str, side: str, count: int, price_cents: int) -> dict:
        """Buy up to `count` contracts at `price_cents` or better; any unfilled part is cancelled."""
        body = {
            "ticker": ticker,
            "action": "buy",
            "side": side,
            "count": count,
            "type": "limit",
            f"{side}_price": price_cents,
            "time_in_force": "immediate_or_cancel",
            "client_order_id": str(uuid.uuid4()),
        }
        return self._request("POST", "/portfolio/orders", json=body, auth=True)["order"]
