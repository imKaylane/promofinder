"""
MercadoLivreOAuth — local file-backed OAuth 2.0 manager (no Redis required).
"""

import json
import logging
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

MELI_AUTH_URL = "https://auth.mercadolivre.com.br/authorization"
MELI_TOKEN_URL = "https://api.mercadolibre.com/oauth/token"

_BASE_DIR = Path(__file__).resolve().parents[2]
_TOKEN_FILE = _BASE_DIR / ".meli_oauth_fallback.json"
_STATE_FILE = _BASE_DIR / ".meli_oauth_states.json"
_STATE_TTL_SECONDS = 600


def _read_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


class MercadoLivreOAuth:
    def _validate_config(self) -> tuple[str, str, str]:
        client_id = (settings.MELI_CLIENT_ID or "").strip()
        client_secret = (settings.MELI_CLIENT_SECRET or "").strip()
        redirect_uri = (settings.MELI_REDIRECT_URI or "").strip()
        if not client_id or not client_secret:
            raise RuntimeError("MELI_CLIENT_ID ou MELI_CLIENT_SECRET não configurados no .env.")
        if not redirect_uri:
            raise RuntimeError("MELI_REDIRECT_URI não configurado no .env.")
        return client_id, client_secret, redirect_uri

    async def create_authorization_url(self) -> str:
        client_id, _, redirect_uri = self._validate_config()
        state = secrets.token_urlsafe(24)

        now = time.time()
        states = {
            k: v for k, v in _read_json(_STATE_FILE).items()
            if isinstance(v, (int, float)) and v > now
        }
        states[state] = now + _STATE_TTL_SECONDS
        _write_json(_STATE_FILE, states)

        params = urlencode({
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "state": state,
        })
        return f"{MELI_AUTH_URL}?{params}"

    async def exchange_code(self, code: str, state: str) -> Dict[str, Any]:
        client_id, client_secret, redirect_uri = self._validate_config()

        now = time.time()
        states = _read_json(_STATE_FILE)
        expires_at = states.pop(state, None)
        _write_json(_STATE_FILE, {k: v for k, v in states.items() if isinstance(v, (int, float)) and v > now})

        if not expires_at or expires_at < now:
            raise ValueError("State OAuth inválido ou expirado. Tente autorizar novamente.")

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                MELI_TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code.strip(),
                    "redirect_uri": redirect_uri,
                },
            )

        if resp.status_code != 200:
            raise RuntimeError(f"Falha ao trocar code no Mercado Livre ({resp.status_code}): {resp.text[:300]}")

        token_data = resp.json()
        self._save_tokens(token_data)
        return token_data

    def _save_tokens(self, token_data: Dict[str, Any]) -> None:
        expires_in = int(token_data.get("expires_in", 21600))
        payload = {
            "access_token": token_data.get("access_token"),
            "refresh_token": token_data.get("refresh_token"),
            "user_id": token_data.get("user_id"),
            "expires_at": time.time() + max(60, expires_in - 120),
        }
        _write_json(_TOKEN_FILE, payload)

    async def _refresh_access_token(self, refresh_token: str) -> Optional[str]:
        client_id, client_secret, _ = self._validate_config()
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                MELI_TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                },
            )
        if resp.status_code != 200:
            logger.warning("Falha ao renovar token OAuth do Mercado Livre: %s %s", resp.status_code, resp.text[:200])
            return None

        token_data = resp.json()
        if not token_data.get("refresh_token"):
            token_data["refresh_token"] = refresh_token
        self._save_tokens(token_data)
        return token_data.get("access_token")

    async def get_access_token(self) -> Optional[str]:
        saved = _read_json(_TOKEN_FILE)
        access_token = saved.get("access_token")
        refresh_token = saved.get("refresh_token")
        expires_at = saved.get("expires_at", 0)

        if access_token and isinstance(expires_at, (int, float)) and time.time() < expires_at:
            return access_token

        if refresh_token:
            return await self._refresh_access_token(refresh_token)

        return None

    async def is_connected(self) -> bool:
        return bool(await self.get_access_token())