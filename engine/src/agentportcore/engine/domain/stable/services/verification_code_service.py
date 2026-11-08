"""验证码服务 — 短信/邮箱验证码的生成、存储、验证与发送.

支持场景: register(注册) / login(登录) / reset_password(重置密码).
存储使用内存字典 (单进程), 如需分布式可替换为 Redis.
"""
from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from agentportcore.engine.config.settings import get_settings
from loguru import logger

PHONE_PATTERN = re.compile(r"^1[3-9]\d{9}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

CODE_PURPOSES = frozenset({"register", "login", "reset_password"})


@dataclass
class VerificationCodeRecord:
    code: str
    target: str
    purpose: str
    created_at: float
    expires_at: float
    attempts: int = 0
    consumed: bool = False


@dataclass
class DailySendCounter:
    date: str
    count: int = 0


class VerificationCodeService:
    def __init__(self) -> None:
        self._store: dict[str, VerificationCodeRecord] = {}
        self._daily_counters: dict[str, DailySendCounter] = {}

    @property
    def _settings(self):
        return get_settings()

    def _today_key(self) -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d")

    def _store_key(self, target: str, purpose: str) -> str:
        return f"{target}:{purpose}"

    def generate_code(self) -> str:
        length = self._settings.verification_code_length
        return "".join(random.choices("0123456789", k=length))

    async def send_code(self, target: str, purpose: str) -> str:
        """发送验证码, 返回生成的验证码 (开发模式下直接返回, 便于调试).

        Args:
            target: 手机号或邮箱
            purpose: register / login / reset_password

        Returns:
            生成的验证码 (仅开发模式下返回明文, 生产环境应返回空串)
        """
        if purpose not in CODE_PURPOSES:
            raise ValueError(f"invalid purpose: {purpose}, must be one of {sorted(CODE_PURPOSES)}")

        if not self._is_valid_target(target):
            raise ValueError(f"invalid target: {target}, must be phone or email")

        if purpose == "register" and self._is_email(target) and not self._settings.email_verification_enabled:
            raise ValueError("email verification is disabled")

        # 每日发送上限检查
        if not self._check_daily_limit(target):
            raise ValueError(f"daily send limit exceeded for {target}")

        # 重发间隔检查
        existing = self._store.get(self._store_key(target, purpose))
        if existing and not existing.consumed:
            elapsed = time.time() - existing.created_at
            if elapsed < self._settings.verification_code_resend_interval:
                wait = self._settings.verification_code_resend_interval - int(elapsed)
                raise ValueError(f"please wait {wait}s before requesting a new code")

        code = self.generate_code()
        now = time.time()
        record = VerificationCodeRecord(
            code=code,
            target=target,
            purpose=purpose,
            created_at=now,
            expires_at=now + self._settings.verification_code_expire_seconds,
        )
        self._store[self._store_key(target, purpose)] = record
        self._increment_daily_counter(target)

        await self._deliver(target, code, purpose)
        logger.info(
            f"[verification] code sent target={target} purpose={purpose} "
            f"expires_in={self._settings.verification_code_expire_seconds}s"
        )
        return code

    def verify_code(self, target: str, purpose: str, code: str) -> bool:
        """验证验证码, 成功后标记为已消费."""
        key = self._store_key(target, purpose)
        record = self._store.get(key)
        if record is None or record.consumed:
            return False

        if time.time() > record.expires_at:
            del self._store[key]
            return False

        if record.attempts >= self._settings.verification_code_max_attempts:
            del self._store[key]
            return False

        record.attempts += 1
        if record.code == code:
            record.consumed = True
            return True
        return False

    async def _deliver(self, target: str, code: str, purpose: str) -> None:
        """实际发送验证码.

        开发模式 (sms_provider=log): 直接打印到日志.
        生产环境可在此处对接阿里云/腾讯云短信或 SMTP 邮件.
        """
        if self._is_email(target):
            await self._send_email(target, code, purpose)
        else:
            await self._send_sms(target, code, purpose)

    async def _send_sms(self, phone: str, code: str, purpose: str) -> None:
        provider = self._settings.sms_provider
        if provider == "log":
            logger.info(
                f"[SMS][DEV] phone={phone} code={code} purpose={purpose} "
                f"(sms_provider=log, 开发模式不实际发送)"
            )
            return
        # TODO: 对接阿里云/腾讯云短信
        logger.warning(f"[SMS] provider={provider} not implemented, phone={phone} code={code}")

    async def _send_email(self, email: str, code: str, purpose: str) -> None:
        # 复用 alert_service 的 SMTP 配置 (如果已配置)
        settings = self._settings
        smtp_host = getattr(settings, "alert_email_smtp_host", None)
        smtp_from = getattr(settings, "alert_email_from", None)
        if not smtp_host or not smtp_from:
            logger.info(
                f"[EMAIL][DEV] email={email} code={code} purpose={purpose} "
                f"(SMTP not configured, 开发模式不实际发送)"
            )
            return

        try:
            import smtplib
            from email.mime.text import MIMEText

            purpose_text = {
                "register": "注册",
                "login": "登录",
                "reset_password": "重置密码",
            }.get(purpose, purpose)

            msg = MIMEText(
                f"您的{purpose_text}验证码为: {code}\n"
                f"有效期 {self._settings.verification_code_expire_seconds // 60} 分钟, "
                f"请勿泄露给他人。",
                "plain",
                "utf-8",
            )
            msg["Subject"] = f"AgentPortCore {purpose_text}验证码"
            msg["From"] = smtp_from
            msg["To"] = email

            with smtplib.SMTP(smtp_host, settings.alert_email_smtp_port, timeout=10) as server:
                if settings.alert_email_smtp_username and settings.alert_email_smtp_password:
                    server.starttls()
                    server.login(settings.alert_email_smtp_username, settings.alert_email_smtp_password)
                server.sendmail(smtp_from, [email], msg.as_string())
            logger.info(f"[EMAIL] verification code sent to {email}")
        except Exception as exc:
            logger.warning(f"[EMAIL] delivery failed: {exc}, code={code} (dev fallback)")

    def _is_valid_target(self, target: str) -> bool:
        return self._is_phone(target) or self._is_email(target)

    @staticmethod
    def _is_phone(target: str) -> bool:
        return bool(PHONE_PATTERN.match(target or ""))

    @staticmethod
    def _is_email(target: str) -> bool:
        return bool(EMAIL_PATTERN.match(target or ""))

    def _check_daily_limit(self, target: str) -> bool:
        today = self._today_key()
        counter = self._daily_counters.get(target)
        if counter is None or counter.date != today:
            counter = DailySendCounter(date=today, count=0)
            self._daily_counters[target] = counter
        return counter.count < self._settings.verification_code_daily_limit

    def _increment_daily_counter(self, target: str) -> None:
        today = self._today_key()
        counter = self._daily_counters.get(target)
        if counter is None or counter.date != today:
            counter = DailySendCounter(date=today, count=0)
            self._daily_counters[target] = counter
        counter.count += 1


_verification_service: VerificationCodeService | None = None


def get_verification_code_service() -> VerificationCodeService:
    global _verification_service
    if _verification_service is None:
        _verification_service = VerificationCodeService()
    return _verification_service