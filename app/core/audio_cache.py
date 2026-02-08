from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import Optional

from .gemini_client import gemini_client
from .settings import settings


logger = logging.getLogger("fwai_call")


class AudioCache:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _key(self, text: str, voice: str, model: str) -> str:
        payload = f"{model}::{voice}::{text}".encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def get_path(self, text: str, voice: str, model: str) -> Path:
        key = self._key(text, voice, model)
        return self.base_dir / f"{key}.wav"

    async def get_or_generate(self, text: str, voice: str, require: bool = False) -> Optional[Path]:
        if not settings.use_gemini_audio_cache and not require:
            return None
        path = self.get_path(text, voice, settings.gemini_audio_model)
        if path.exists():
            return path
        audio_bytes = await self._generate_with_retry(text, voice)
        if not audio_bytes:
            return None
        path.write_bytes(audio_bytes)
        return path

    async def _generate_with_retry(self, text: str, voice: str) -> bytes | None:
        for attempt in range(3):
            try:
                audio_bytes = await gemini_client.generate_audio(
                    settings.gemini_audio_model, text, voice
                )
                if audio_bytes:
                    return audio_bytes
            except Exception as exc:
                logger.warning(
                    "audio_cache_failed",
                    extra={"error": str(exc), "attempt": attempt + 1},
                )
            await asyncio.sleep(0.4 * (attempt + 1))
        return None


audio_cache = AudioCache(settings.data_path / "audio_cache")
