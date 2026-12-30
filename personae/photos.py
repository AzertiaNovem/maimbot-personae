"""照片。片段发生之后才去“洗”，洗好前聊天里只知道拍过。"""

from base64 import b64decode, b64encode
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Dict

import asyncio
import logging

from PIL import Image
import httpx

from .models import Dossier, Event, Persona, Photo
from .store import Store

logger = logging.getLogger("plugin.azertianovem.maimbot-personae")

ART_GENERATE = "1021143806.mais_art_journal.generate_image"
THUMB_EDGE = 360
MAX_BYTES = 20 * 1024 * 1024
_SUFFIX = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


class PhotoError(RuntimeError):
    """照片没有生成出来。"""


def check_image(data: bytes) -> str:
    """确认真的是图片，返回扩展名。"""
    if len(data) > MAX_BYTES:
        raise PhotoError("图片超过 20 MiB")
    try:
        with Image.open(BytesIO(data)) as image:
            image.verify()
            kind = image.format or ""
    except Exception as error:
        raise PhotoError("接口返回的内容不是图片") from error
    if kind not in _SUFFIX:
        raise PhotoError(f"不支持的图片格式：{kind}")
    return _SUFFIX[kind]


def make_thumb(source: Path, target: Path) -> None:
    with Image.open(source) as image:
        small = image.convert("RGB")
        small.thumbnail((THUMB_EDGE, THUMB_EDGE))
        small.save(target, "JPEG", quality=82)


class PhotoStudio:
    def __init__(self, ctx: Any, store: Store, folder: Path, settings: Callable[[], Any]) -> None:
        self._ctx = ctx
        self._store = store
        self._folder = folder
        self._settings = settings

    @property
    def enabled(self) -> bool:
        return self._settings().provider != "none"

    def max_photos(self) -> int:
        return self._settings().max_per_event if self.enabled else 0

    async def develop(self, photo_id: str) -> None:
        photo = self._store.need(Photo, photo_id)
        photo.status = "generating"
        self._store.put(photo)
        try:
            data = await self._generate(photo)
            photo.file = await asyncio.to_thread(self._save, photo, data)
        except asyncio.CancelledError:
            photo.status = "waiting"
            self._store.put(photo)
            raise
        except Exception as error:
            # 外部接口什么都可能抛；照片必须有个了结，否则这件事永远等不到讲出来的时候。
            photo.status, photo.error = "failed", str(error) or type(error).__name__
            logger.warning("照片「%s」没有洗出来：%s", photo.caption, photo.error)
        else:
            photo.status, photo.error = "ready", ""
        self._store.put(photo)

    def _save(self, photo: Photo, data: bytes) -> str:
        suffix = check_image(data)
        self._folder.mkdir(parents=True, exist_ok=True)
        path = self._folder / f"{photo.id}{suffix}"
        path.write_bytes(data)
        make_thumb(path, self._folder / f"{photo.id}.thumb.jpg")
        return path.name

    def _prompt(self, photo: Photo) -> str:
        persona = self._store.need(Persona, photo.persona_id)
        dossier = persona.dossier or Dossier()
        parts = [photo.prompt]
        if photo.kind == "selfie" and dossier.appearance:
            parts.append(f"自拍的人：{dossier.appearance}")
        parts.append(self._settings().style)
        return "。".join(part.strip("。 ") for part in parts if part.strip("。 "))

    async def _generate(self, photo: Photo) -> bytes:
        settings = self._settings()
        if settings.provider == "art_journal":
            return await self._from_art_journal(photo)
        if settings.provider == "openai":
            return await self._from_endpoint(photo)
        raise PhotoError("没有启用生图")

    async def _from_art_journal(self, photo: Photo) -> bytes:
        settings = self._settings()
        event = self._store.need(Event, photo.event_id)
        args: Dict[str, Any] = {
            "prompt": self._prompt(photo), "model_id": settings.art_model_id, "selfie_mode": photo.kind == "selfie",
            "activity_description": event.occasion, "activity_location": event.place,
        }
        result = await self._ctx.call_capability(
            "api.call", timeout_ms=settings.timeout_seconds * 1000, api_name=ART_GENERATE, version="1", args=args)
        if not isinstance(result, dict) or not result.get("success") or not result.get("image_base64"):
            reason = result.get("error") if isinstance(result, dict) else ""
            raise PhotoError(f"麦麦绘卷没有给出图片：{reason or '未知原因'}")
        return b64decode(result["image_base64"])

    async def _from_endpoint(self, photo: Photo) -> bytes:
        settings = self._settings()
        if not settings.model:
            raise PhotoError("还没有填写图片模型名")
        headers = {"Authorization": f"Bearer {settings.api_key}"} if settings.api_key else {}
        body = {"model": settings.model, "prompt": self._prompt(photo), "size": settings.size, "n": 1}
        async with httpx.AsyncClient(timeout=settings.timeout_seconds, follow_redirects=True) as client:
            response = await client.post(f"{settings.base_url.rstrip('/')}/images/generations", json=body, headers=headers)
            if response.is_error:
                raise PhotoError(f"图片接口返回 {response.status_code}：{response.text[:200]}")
            try:
                item = response.json()["data"][0]
            except (ValueError, KeyError, IndexError, TypeError) as error:
                raise PhotoError("图片接口的返回格式不认识") from error
            if item.get("b64_json"):
                return b64decode(item["b64_json"])
            if not item.get("url"):
                raise PhotoError("图片接口没有返回图片")
            # 图片地址可能在别的主机上，密钥只给接口本身。
            picture = await client.get(item["url"])
            picture.raise_for_status()
            return picture.content

    def _path(self, name: str) -> Path:
        path = (self._folder / name).resolve()
        if path.parent != self._folder.resolve() or not path.is_file():
            raise PhotoError("照片文件不见了")
        return path

    def full_base64(self, photo: Photo) -> str:
        return b64encode(self._path(photo.file).read_bytes()).decode("ascii")

    def thumb_data_url(self, photo: Photo) -> str:
        data = self._path(f"{photo.id}.thumb.jpg").read_bytes()
        return f"data:image/jpeg;base64,{b64encode(data).decode('ascii')}"

    def forget(self, persona_id: str) -> None:
        for photo in self._store.all(Photo, persona_id):
            for path in self._folder.glob(f"{photo.id}.*"):
                path.unlink()
