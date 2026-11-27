from __future__ import annotations

import time
from typing import Any

import jwt
import webauthn
from agentportcore.engine.config.settings import get_settings
from loguru import logger
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url, options_to_json
from webauthn.helpers.structs import (
    AuthenticatorAttachment,
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    PublicKeyCredentialType,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

_CHALLENGE_TTL_SECONDS = 300


class PasskeyError(Exception):
    """Passkey/WebAuthn 流程失败。"""


class PasskeyService:
    """7.8.7 Passkey / WebAuthn 无密码登录.

    - challenge 用服务端短期 JWT 签名返回前端, 回调时校验取回, 无需服务端存储/Redis
    - rp_id 可配置或从请求 Host 推导; origin 白名单空则信任请求来源 (dev/local), 非空严格校验 (prod fail-close)
    - passkey 与 TOTP MFA 并存; passkey 登录完成即视为强认证, 不额外要求 MFA
    """

    def resolve_rp_id(self, host: str | None) -> str:
        settings = get_settings()
        if settings.passkey_rp_id:
            return settings.passkey_rp_id
        hostname = (host or "localhost").split(":")[0]
        return hostname or "localhost"

    def check_origin(self, origin: str | None) -> str:
        if not origin:
            raise PasskeyError("缺少请求 Origin, 无法完成 WebAuthn 校验")
        settings = get_settings()
        if settings.passkey_allowed_origins and origin not in settings.passkey_allowed_origins:
            raise PasskeyError(f"Origin 不在白名单: {origin}")
        return origin

    def _sign_challenge(self, kind: str, uid: str, challenge: bytes) -> str:
        settings = get_settings()
        now = time.time()
        payload = {
            "type": f"passkey_{kind}",
            "uid": uid,
            "challenge": bytes_to_base64url(challenge),
            "iat": int(now),
            "exp": int(now + _CHALLENGE_TTL_SECONDS),
        }
        return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)

    def _verify_challenge(self, token: str, kind: str, uid: str) -> bytes:
        if not token:
            raise PasskeyError("缺少 challenge token")
        settings = get_settings()
        try:
            payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        except jwt.InvalidTokenError as exc:
            raise PasskeyError("challenge token 无效或已过期") from exc
        if payload.get("type") != f"passkey_{kind}" or payload.get("uid") != uid:
            raise PasskeyError("challenge token 与用户/流程不匹配")
        return base64url_to_bytes(payload["challenge"])

    def begin_registration(self, uid: str, username: str, rp_id: str) -> dict[str, Any]:
        settings = get_settings()
        options = webauthn.generate_registration_options(
            rp_id=rp_id,
            rp_name=settings.passkey_rp_name,
            user_id=uid.encode("utf-8"),
            user_name=username,
            user_display_name=username,
            authenticator_selection=AuthenticatorSelectionCriteria(
                authenticator_attachment=AuthenticatorAttachment.PLATFORM,
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.PREFERRED,
            ),
        )
        challenge_token = self._sign_challenge("reg", uid, options.challenge)
        return {"options": options_to_json(options), "challenge_token": challenge_token}

    def finish_registration(
        self,
        uid: str,
        credential: dict[str, Any] | str,
        challenge_token: str,
        expected_rp_id: str,
        expected_origin: str | list[str],
    ) -> dict[str, Any]:
        challenge = self._verify_challenge(challenge_token, "reg", uid)
        try:
            verified = webauthn.verify_registration_response(
                credential=credential,
                expected_challenge=challenge,
                expected_rp_id=expected_rp_id,
                expected_origin=expected_origin,
                require_user_verification=True,
            )
        except Exception as exc:
            logger.error("[passkey] registration verify failed: %s", exc)
            raise PasskeyError(f"Passkey 注册校验失败: {exc}") from exc
        return {
            "credential_id": bytes_to_base64url(verified.credential_id),
            "public_key": bytes_to_base64url(verified.credential_public_key),
            "sign_count": verified.sign_count,
            "transports": list(credential.get("response", {}).get("transports", []) or [])
            if isinstance(credential, dict)
            else [],
        }

    def begin_authentication(
        self, uid: str, credentials: list[dict[str, Any]], rp_id: str
    ) -> dict[str, Any]:
        allow = []
        for cred in credentials:
            try:
                allow.append(
                    PublicKeyCredentialDescriptor(
                        id=base64url_to_bytes(cred["credential_id"]),
                        type=PublicKeyCredentialType.PUBLIC_KEY,
                        transports=cred.get("transports") or None,
                    )
                )
            except Exception:
                continue
        options = webauthn.generate_authentication_options(
            rp_id=rp_id,
            allow_credentials=allow or None,
            user_verification=UserVerificationRequirement.PREFERRED,
        )
        challenge_token = self._sign_challenge("auth", uid, options.challenge)
        return {"options": options_to_json(options), "challenge_token": challenge_token}

    def finish_authentication(
        self,
        uid: str,
        credentials: list[dict[str, Any]],
        credential: dict[str, Any] | str,
        challenge_token: str,
        expected_rp_id: str,
        expected_origin: str | list[str],
    ) -> dict[str, Any]:
        challenge = self._verify_challenge(challenge_token, "auth", uid)
        cred_id_b64 = None
        if isinstance(credential, dict):
            cred_id_b64 = credential.get("id") or credential.get("rawId")
        matched = next(
            (c for c in credentials if c.get("credential_id") == cred_id_b64),
            None,
        )
        if matched is None:
            raise PasskeyError("未找到匹配的 Passkey 凭证")
        try:
            verified = webauthn.verify_authentication_response(
                credential=credential,
                expected_challenge=challenge,
                expected_rp_id=expected_rp_id,
                expected_origin=expected_origin,
                credential_public_key=base64url_to_bytes(matched["public_key"]),
                credential_current_sign_count=int(matched.get("sign_count", 0)),
                require_user_verification=True,
            )
        except Exception as exc:
            logger.error("[passkey] authentication verify failed: %s", exc)
            raise PasskeyError(f"Passkey 登录校验失败: {exc}") from exc
        return {"credential_id": matched["credential_id"], "new_sign_count": verified.new_sign_count}


_passkey_service: PasskeyService | None = None


def get_passkey_service() -> PasskeyService:
    global _passkey_service
    if _passkey_service is None:
        _passkey_service = PasskeyService()
    return _passkey_service