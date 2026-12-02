from __future__ import annotations

import time
import uuid
from typing import Any

import httpx
import jwt
from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.domain.stable.services.auth_service import get_auth_service
from authlib.integrations.httpx_client import AsyncOAuth2Client
from loguru import logger

_STATE_TTL_SECONDS = 600


class SsoError(Exception):
    """SSO 流程失败。"""


class SsoService:
    """7.8.1 OAuth2 / OIDC SSO (Authlib AsyncOAuth2Client).

    - 支持 OIDC discovery 自动发现端点, 亦可显式配置 authorize/access/userinfo URL
    - state 用服务端 JWT 短期签名防 CSRF (10min), 不依赖 session middleware
    - 身份归一化: 优先 userinfo endpoint (access_token 调用), 回退 id_token 解析
    """

    def __init__(self) -> None:
        self._discovery_cache: dict[str, dict[str, Any]] = {}

    def get_provider(self, name: str):
        return get_settings().sso_providers.get(name)

    async def _discover(self, cfg) -> dict[str, Any]:
        if not cfg.discovery_url:
            return {}
        cached = self._discovery_cache.get(cfg.discovery_url)
        if cached is not None:
            return cached
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(cfg.discovery_url)
                resp.raise_for_status()
                meta = resp.json()
        except Exception as exc:
            logger.error("[sso] discovery failed for %s: %s", cfg.discovery_url, exc)
            raise SsoError(f"SSO discovery 失败: {exc}") from exc
        self._discovery_cache[cfg.discovery_url] = meta
        return meta

    async def _endpoints(self, cfg) -> tuple[str | None, str | None, str | None]:
        meta = await self._discover(cfg)
        return (
            meta.get("authorization_endpoint") or cfg.authorize_url,
            meta.get("token_endpoint") or cfg.access_token_url,
            meta.get("userinfo_endpoint") or cfg.userinfo_url,
        )

    def create_state_token(self, provider: str) -> str:
        now = time.time()
        payload = {
            "type": "sso_state",
            "provider": provider,
            "jti": uuid.uuid4().hex,
            "iat": int(now),
            "exp": int(now + _STATE_TTL_SECONDS),
        }
        return get_auth_service().sign_token(payload)

    def verify_state_token(self, state: str, provider: str) -> bool:
        if not state:
            return False
        payload = get_auth_service().decode_token(state)
        if payload is None:
            return False
        return payload.get("type") == "sso_state" and payload.get("provider") == provider

    async def build_authorize_url(self, provider: str, callback_url: str) -> str:
        cfg = self.get_provider(provider)
        if cfg is None:
            raise SsoError(f"未知 SSO provider: {provider}")
        authorize_url, _, _ = await self._endpoints(cfg)
        if not authorize_url:
            raise SsoError(f"provider {provider} 未配置 authorize_url 且无 discovery")
        state = self.create_state_token(provider)
        client = AsyncOAuth2Client(
            client_id=cfg.client_id,
            client_secret=cfg.get_plain_client_secret(),
            scope=" ".join(cfg.scopes),
        )
        url, _ = client.create_authorization_url(
            authorize_url, redirect_uri=callback_url, state=state
        )
        return url

    async def exchange(self, provider: str, callback_url: str, code: str) -> dict[str, Any]:
        cfg = self.get_provider(provider)
        if cfg is None:
            raise SsoError(f"未知 SSO provider: {provider}")
        _, token_url, userinfo_url = await self._endpoints(cfg)
        if not token_url:
            raise SsoError(f"provider {provider} 未配置 access_token_url 且无 discovery")
        client = AsyncOAuth2Client(
            client_id=cfg.client_id,
            client_secret=cfg.get_plain_client_secret(),
            scope=" ".join(cfg.scopes),
        )
        try:
            token = await client.fetch_token(token_url, code=code, redirect_uri=callback_url)
        except Exception as exc:
            logger.error("[sso] fetch_token failed for %s: %s", provider, exc)
            raise SsoError(f"SSO 换取 token 失败: {exc}") from exc

        identity = self._identity_from_id_token(token.get("id_token"))
        if userinfo_url and (not identity.get("sub") or not identity.get("email")):
            try:
                async with httpx.AsyncClient(timeout=10.0) as http:
                    resp = await http.get(
                        userinfo_url,
                        headers={"Authorization": f"Bearer {token.get('access_token')}"},
                    )
                    resp.raise_for_status()
                    info = resp.json()
                identity = self._normalize_identity(info, identity)
            except Exception as exc:
                logger.warning("[sso] userinfo fetch failed for %s: %s", provider, exc)

        if not identity.get("sub"):
            raise SsoError("SSO 身份信息缺少 sub, 无法建立账号映射")
        return identity

    @staticmethod
    def _normalize_groups(raw: Any) -> list[str]:
        """归一化 OIDC/SCIM groups claim 为字符串标识列表.

        企业 IdP (Entra ID/Okta) 的 groups claim 通常为组 ID 字符串列表, 部分配置
        下发对象列表 ({id/displayName/value}); 此处统一抽取字符串标识, 作为
        group_members 的 external_id 数据汇来源.
        """
        if not isinstance(raw, list):
            return []
        result: list[str] = []
        for item in raw:
            if isinstance(item, str):
                if item:
                    result.append(item)
            elif isinstance(item, dict):
                gid = item.get("id") or item.get("value") or item.get("externalId") or item.get("displayName")
                if isinstance(gid, str) and gid:
                    result.append(gid)
        # 去重保序
        seen: set[str] = set()
        deduped: list[str] = []
        for g in result:
            if g not in seen:
                seen.add(g)
                deduped.append(g)
        return deduped

    @staticmethod
    def _identity_from_id_token(id_token: str | None) -> dict[str, Any]:
        if not id_token:
            return {}
        try:
            claims = jwt.decode(id_token, options={"verify_signature": False})
        except jwt.InvalidTokenError:
            return {}
        return {
            "sub": claims.get("sub"),
            "email": claims.get("email"),
            "name": claims.get("name") or claims.get("preferred_username"),
            "groups": SsoService._normalize_groups(claims.get("groups")),
        }

    @staticmethod
    def _normalize_identity(info: dict, fallback: dict) -> dict[str, Any]:
        groups = SsoService._normalize_groups(info.get("groups"))
        if not groups:
            groups = fallback.get("groups") or []
        return {
            "sub": info.get("sub") or fallback.get("sub"),
            "email": info.get("email") or fallback.get("email"),
            "name": info.get("name") or info.get("preferred_username") or fallback.get("name"),
            "groups": groups,
        }


_sso_service: SsoService | None = None


def get_sso_service() -> SsoService:
    global _sso_service
    if _sso_service is None:
        _sso_service = SsoService()
    return _sso_service
