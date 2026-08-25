from __future__ import annotations

import logging
import time
from pathlib import Path

import msal

from app.ingest.onenote.config import ExportConfig


LOGGER = logging.getLogger(__name__)


class AuthenticationError(RuntimeError):
    """Raised when acquiring a Microsoft Graph token fails."""


class GraphAuthenticator:
    def __init__(self, config: ExportConfig) -> None:
        self._config = config
        self._cache = msal.SerializableTokenCache()
        self._cache_path = config.token_cache_path
        self._access_token: str | None = None
        self._access_token_expires_at: float = 0.0

    def acquire_access_token(self) -> str:
        if self._access_token and time.time() < self._access_token_expires_at:
            return self._access_token

        self._load_cache()
        app = msal.PublicClientApplication(
            client_id=self._config.client_id,
            authority=f"https://login.microsoftonline.com/{self._config.tenant_id}",
            token_cache=self._cache,
        )

        accounts = app.get_accounts()
        if accounts:
            result = app.acquire_token_silent(list(self._config.scopes), account=accounts[0])
            if result and "access_token" in result:
                self._save_cache()
                return self._store_access_token(result)

        flow = app.initiate_device_flow(scopes=list(self._config.scopes))
        if "user_code" not in flow:
            raise AuthenticationError(f"Device code flow could not be initiated: {flow}")

        print(flow["message"], flush=True)
        result = app.acquire_token_by_device_flow(flow)
        self._save_cache()

        if "access_token" not in result:
            error = result.get("error_description") or result.get("error") or str(result)
            raise AuthenticationError(f"Microsoft authentication failed: {error}")

        LOGGER.info("Authenticated with Microsoft Graph as delegated user.")
        return self._store_access_token(result)

    def _load_cache(self) -> None:
        if self._cache_path.exists():
            self._cache.deserialize(self._cache_path.read_text(encoding="utf-8"))

    def _save_cache(self) -> None:
        if not self._cache.has_state_changed:
            return
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        self._cache_path.write_text(self._cache.serialize(), encoding="utf-8")

    def _store_access_token(self, result: dict[str, object]) -> str:
        access_token = str(result["access_token"])
        expires_in = int(result.get("expires_in", 3600))
        self._access_token = access_token
        self._access_token_expires_at = time.time() + max(expires_in - 300, 60)
        return access_token
