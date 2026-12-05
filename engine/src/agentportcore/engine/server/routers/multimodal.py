from __future__ import annotations

import io
import os
import time
import uuid
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from loguru import logger

from agentportcore.engine.config.settings import get_settings
from agentportcore.engine.infrastructure.multimodal.image_processor import ImageProcessor
from agentportcore.engine.server.deps.auth import get_optional_current_user
from agentportcore.engine.server.deps.object_auth import (
    filter_minio_prefixes,
    grant_minio_owner,
    minio_resource_id,
    prefix_chain,
    require_minio_key_access,
)

router = APIRouter(prefix="/multimodal", tags=["multimodal"])


_IMAGE_MIMES = {
    "image/jpeg", "image/png", "image/webp", "image/gif", "image/bmp",
    "image/tiff", "image/heic",
}

_AUDIO_MIMES = {
    "audio/mpeg", "audio/wav", "audio/ogg", "audio/flac", "audio/mp4",
    "audio/aac", "audio/opus", "audio/webm",
}

_VIDEO_MIMES = {
    "video/mp4", "video/webm", "video/ogg", "video/quicktime",
}

_DOCUMENT_MIMES = {
    "application/pdf", "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "text/plain", "text/markdown", "text/csv", "text/html", "text/html; charset=utf-8",
    "application/json", "text/xml", "application/xml",
}

_DOCUMENT_EXTS = {
    ".pdf", ".doc", ".docx", ".md", ".markdown", ".txt",
    ".csv", ".tsv", ".json", ".html", ".htm", ".xml", ".yaml", ".yml",
}

_ALLOWED_MIMES = _IMAGE_MIMES | _AUDIO_MIMES | _VIDEO_MIMES | _DOCUMENT_MIMES

_UPLOAD_MAX_BYTES = 50 * 1024 * 1024


_MAGIC_NUMBERS: list[tuple[bytes, str]] = [
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"RIFF", "image/webp"),
    (b"BM", "image/bmp"),
    (b"\x49\x49\x2a\x00", "image/tiff"),
    (b"\x4d\x4d\x00\x2a", "image/tiff"),
    (b"\x00\x00\x00\x18ftypheic", "image/heic"),
    (b"ID3", "audio/mpeg"),
    (b"\xff\xfb", "audio/mpeg"),
    (b"\xff\xf3", "audio/mpeg"),
    (b"\xff\xf2", "audio/mpeg"),
    (b"RIFF", "audio/wav"),
    (b"OggS", "audio/ogg"),
    (b"fLaC", "audio/flac"),
    (b"ftyp", "video/mp4"),
    (b"\x1aE\xdf\xa3", "video/webm"),
    (b"%PDF-", "application/pdf"),
]


def _detect_magic_mime(data: bytes) -> str | None:
    if not data:
        return None
    sample = data[:16]
    if sample.startswith(b"RIFF") and len(data) >= 12:
        sub = data[8:12]
        if sub == b"WEBP":
            return "image/webp"
        if sub == b"WAVE":
            return "audio/wav"
        if sub == b"AVI\x20":
            return "video/avi"
    for sig, mime in _MAGIC_NUMBERS:
        if sig == b"RIFF":
            continue
        if sample.startswith(sig[: len(sig)]):
            return mime
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return "video/mp4"
    return None


def _gen_key(ext: str, prefix: str = "uploads") -> str:
    ts = time.strftime("%Y%m%d")
    fid = uuid.uuid4().hex[:16]
    return f"{prefix}/{ts}/{fid}{ext}"


def _ext_from_filename(name: str) -> str:
    _, ext = os.path.splitext(name or "")
    return ext.lower() or ".bin"


def _mime_to_category(mime: str) -> str:
    if mime in _IMAGE_MIMES:
        return "image"
    if mime in _AUDIO_MIMES:
        return "audio"
    if mime in _VIDEO_MIMES:
        return "video"
    return "file"


def _object_proxy_url(key: str, actor: str) -> str:
    """生成多模态对象的预览/下载 URL.

    优先使用 multimodal_minio_public_base (CDN / 公开代理, 可匿名直连);
    否则走引擎代理 {multimodal_object_proxy_base}/v1/multimodal/object/{key} 并附带 uid 供鉴权.
    默认不直连 MinIO: private bucket 匿名访问返回 403 AccessDenied, 且无法做权限校验.
    """
    s = get_settings()
    if s.multimodal_minio_public_base:
        base = s.multimodal_minio_public_base.rstrip("/")
        return f"{base}/{quote(key, safe='/')}"
    proxy_base = (s.multimodal_object_proxy_base or "/api/engine").rstrip("/")
    return f"{proxy_base}/v1/multimodal/object/{quote(key, safe='/')}?uid={quote(actor, safe='')}"


def _effective_uid(uid_param: str, current_user: Any) -> str:
    """解析实际操作人 uid: 显式 uid 参数优先 (前端契约), 缺省回退到 Bearer token 解析的真实 uid.

    两者皆无 => 返回空串, 由调用方 fail-close (401). 永不回退到 'default-user' 放行.
    """
    if uid_param and uid_param != "default-user":
        return uid_param
    cu_uid = getattr(current_user, "uid", None) if current_user is not None else None
    if cu_uid:
        return str(cu_uid)
    return ""


@router.post("/upload")
async def upload_file(
    file: UploadFile = File(...),
    compress: bool = Form(True),
    generate_thumbnail: bool = Form(False),
    prefix: str = Form("uploads"),
    folder: str = Form(""),
    uid: str = Form(""),
    current_user: Any = Depends(get_optional_current_user),
):
    s = get_settings()
    actor = _effective_uid(uid, current_user)
    if not actor:
        raise HTTPException(status_code=401, detail="authentication required")
    target_folder = (folder or prefix or "uploads").strip("/")
    raw = await file.read()
    if len(raw) > _UPLOAD_MAX_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"file too large ({len(raw)} bytes > {_UPLOAD_MAX_BYTES})",
        )
    if not raw:
        raise HTTPException(status_code=400, detail="empty file")

    filename = file.filename or "unnamed"
    mime = (file.content_type or "application/octet-stream").split(";")[0].strip()
    ext = _ext_from_filename(filename)

    detected_mime = _detect_magic_mime(raw)
    if detected_mime and detected_mime != mime:
        logger.warning(
            f"multimodal upload {filename}: declared mime={mime} vs "
            f"magic-detected={detected_mime}; using magic-detected"
        )
        mime = detected_mime

    if mime not in _ALLOWED_MIMES:
        _mime_to_category(mime)
        is_doc_ext = ext in _DOCUMENT_EXTS
        if not is_doc_ext and mime not in _DOCUMENT_MIMES:
            raise HTTPException(
                status_code=400,
                detail=f"unsupported file type: {mime} (ext={ext}). "
                       f"Allowed images: {sorted(_IMAGE_MIMES)[:3]}..., "
                       f"audio: {sorted(_AUDIO_MIMES)[:3]}..., "
                       f"video: {sorted(_VIDEO_MIMES)[:3]}..., "
                       f"document exts: {sorted(_DOCUMENT_EXTS)}",
            )

    if _mime_to_category(mime) == "file":
        if ext not in _DOCUMENT_EXTS:
            raise HTTPException(
                status_code=400,
                detail=f"unsupported file extension: {ext}. Allowed document exts: {sorted(_DOCUMENT_EXTS)}",
            )

    category = _mime_to_category(mime)

    from agentportcore.engine.infrastructure.multimodal.storage import get_multimodal_store

    store = get_multimodal_store()
    public_base = s.multimodal_minio_public_base

    upload_dir = f"{s.multimodal_minio_upload_dir}/{target_folder}" if s.multimodal_minio_upload_dir else target_folder

    stored_bytes = raw
    stored_format = None
    width = height = None
    thumb_url = None

    if category == "image" and compress and s.multimodal_image_compress_enabled:
        try:
            proc = ImageProcessor(
                max_pixels=s.multimodal_image_max_pixels,
                quality=s.multimodal_image_quality,
                compress_enabled=True,
            )
            processed = proc.process(raw, filename_hint=filename)
            stored_bytes = processed.data
            stored_format = processed.format
            width = processed.width
            height = processed.height
            ext = _ext_from_filename(filename)
            logger.debug(
                f"multimodal upload: compressed {filename} "
                f"{processed.original_bytes}->{processed.compressed_bytes} bytes"
            )
        except Exception as exc:
            logger.warning(f"multimodal upload: image compress failed for {filename}: {exc}; using raw")

    key = _gen_key(ext, prefix=upload_dir)
    await store.put(key, stored_bytes)
    await grant_minio_owner(s.multimodal_minio_bucket, upload_dir, actor)

    if category == "image" and generate_thumbnail:
        try:
            proc = ImageProcessor(thumbnail_size=(256, 256), compress_enabled=True)
            thumb = proc.thumbnail(stored_bytes, filename_hint=filename)
            thumb_key = _gen_key(f".{thumb.format.lower()}", prefix=f"{upload_dir}/thumbs")
            await store.put(thumb_key, thumb.data)
            thumb_url = _object_proxy_url(thumb_key, actor)
        except Exception as exc:
            logger.warning(f"multimodal upload: thumbnail failed for {filename}: {exc}")

    return {
        "key": key,
        "url": _object_proxy_url(key, actor),
        "public_base": public_base,
        "filename": filename,
        "mime_type": mime,
        "category": category,
        "stored_bytes": len(stored_bytes),
        "original_bytes": len(raw),
        "format": stored_format,
        "width": width,
        "height": height,
        "thumbnail_url": thumb_url,
    }


@router.get("/objects")
async def list_objects(
    prefix: str = Query(""),
    folder: str = Query(""),
    uid: str = Query(""),
    current_user: Any = Depends(get_optional_current_user),
) -> list[dict[str, Any]]:
    from agentportcore.engine.infrastructure.multimodal.storage import get_multimodal_store
    from agentportcore.engine.infrastructure.object_store.base import get_tenant_prefix

    actor = _effective_uid(uid, current_user)
    if not actor:
        raise HTTPException(status_code=401, detail="authentication required")
    store = get_multimodal_store()
    bucket = get_settings().multimodal_minio_bucket
    items = await store.list(prefix=(folder or prefix))

    # store.list 返回物理 key (带 tenant/{tid}/ 前缀, 由 _tenant_key 注入),
    # 而授权 grant 用的是逻辑前缀 (upload_dir, 不含 tenant). 需还原为逻辑 key 再做
    # prefix_chain / 授权匹配, 且返回前端也统一用逻辑 key: 预览走引擎代理、删除传参
    # 都依赖逻辑 key 与授权前缀对齐, 否则物理 key 带 tenant/ 前缀会导致权限校验
    # fail-close => 预览 403 / 删除 minio access denied.
    tenant_prefix = get_tenant_prefix()

    def _logical_key(raw: str) -> str:
        if tenant_prefix and raw.startswith(tenant_prefix):
            return raw[len(tenant_prefix):]
        return raw

    all_prefixes: set[str] = {""}
    for it in items:
        all_prefixes.update(prefix_chain(_logical_key(it.get("key", ""))))
    allowed = await filter_minio_prefixes(bucket, sorted(all_prefixes), actor)

    visible: list[dict[str, Any]] = []
    for it in items:
        logical = _logical_key(it.get("key", ""))
        chain = prefix_chain(logical) or [""]
        if any(minio_resource_id(bucket, p) in allowed for p in chain):
            it["key"] = logical
            it["url"] = _object_proxy_url(logical, actor)
            it["public_url"] = it["url"]
            visible.append(it)
    return visible


@router.get("/object/{key:path}")
async def get_object(
    key: str,
    uid: str = Query(""),
    current_user: Any = Depends(get_optional_current_user),
):
    from agentportcore.engine.infrastructure.multimodal.storage import get_multimodal_store

    actor = _effective_uid(uid, current_user)
    if not actor:
        raise HTTPException(status_code=401, detail="authentication required")
    bucket = get_settings().multimodal_minio_bucket
    await require_minio_key_access(bucket, key, actor, capability="read")
    store = get_multimodal_store()
    data = await store.get(key)
    if data is None:
        raise HTTPException(status_code=404, detail="object not found")
    return StreamingResponse(io.BytesIO(data), media_type="application/octet-stream")


@router.delete("/object/{key:path}")
async def delete_object(
    key: str,
    uid: str = Query(""),
    current_user: Any = Depends(get_optional_current_user),
):
    from agentportcore.engine.infrastructure.multimodal.storage import get_multimodal_store

    actor = _effective_uid(uid, current_user)
    if not actor:
        raise HTTPException(status_code=401, detail="authentication required")
    bucket = get_settings().multimodal_minio_bucket
    await require_minio_key_access(bucket, key, actor, capability="write")
    store = get_multimodal_store()
    exists = await store.exists(key)
    if not exists:
        raise HTTPException(status_code=404, detail="object not found")
    await store.delete(key)


@router.get("/healthz")
async def multimodal_healthz() -> dict:
    results: dict[str, Any] = {}
    overall = "ok"

    try:
        from agentportcore.engine.infrastructure.multimodal.provider import get_multimodal_provider

        provider = get_multimodal_provider()
        states = provider.circuit_states()
        for name, info in states.items():
            results[name] = {
                "state": info["state"],
                "failure_count": info["failure_count"],
                "last_failure_ts": info["last_failure_ts"],
            }
            if info["state"] == "OPEN":
                overall = "degraded"
    except Exception:
        pass

    try:
        from agentportcore.engine.infrastructure.multimodal.storage import get_multimodal_store

        store = get_multimodal_store()
        results["storage"] = {"type": type(store).__name__, "reachable": True}
    except Exception as exc:
        overall = "degraded"
        results["storage"] = {"reachable": False, "error": str(exc)[:200]}

    return {"status": overall, "endpoints": results}