from __future__ import annotations

import base64
import httpx
from typing import Any, Dict, List

from .settings import settings


class GeminiClient:
    def __init__(self) -> None:
        self.api_key = settings.google_api_key

    async def generate_text(self, model: str, prompt: str) -> str:
        if not self.api_key:
            return ""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {"Content-Type": "application/json"}
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": prompt}],
                }
            ]
        }
        params = {"key": self.api_key}
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json=payload, headers=headers, params=params)
            response.raise_for_status()
            data = response.json()
        return self._extract_text(data)

    async def generate_audio(self, model: str, prompt: str, voice: str) -> bytes | None:
        if not self.api_key:
            return None
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {"Content-Type": "application/json"}
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": prompt}],
                }
            ],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice}
                    }
                },
            },
        }
        params = {"key": self.api_key}
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(url, json=payload, headers=headers, params=params)
            response.raise_for_status()
            data = response.json()
        audio_b64 = self._extract_audio_base64(data)
        if not audio_b64:
            return None
        return base64.b64decode(audio_b64)

    async def summarize(self, transcript: List[Dict[str, Any]]) -> str:
        prompt = self._summary_prompt(transcript)
        return await self.generate_text(settings.gemini_text_model, prompt)

    @staticmethod
    def _extract_text(data: Dict[str, Any]) -> str:
        candidates = data.get("candidates", [])
        if not candidates:
            return ""
        parts = candidates[0].get("content", {}).get("parts", [])
        for part in parts:
            if "text" in part:
                return part["text"].strip()
        return ""

    @staticmethod
    def _extract_audio_base64(data: Dict[str, Any]) -> str:
        candidates = data.get("candidates", [])
        if not candidates:
            return ""
        parts = candidates[0].get("content", {}).get("parts", [])
        for part in parts:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and "data" in inline:
                return inline["data"]
        return ""

    @staticmethod
    def _summary_prompt(transcript: List[Dict[str, Any]]) -> str:
        lines = []
        for turn in transcript:
            q = turn.get("question", "")
            a = turn.get("answer", "")
            if q or a:
                lines.append(f"Q: {q}\nA: {a}")
        transcript_text = "\n".join(lines)
        return (
            "Summarize this sales call in 5-7 bullet points. Include key needs, "
            "interest level, objections, and next steps.\n\n"
            f"Transcript:\n{transcript_text}"
        )


gemini_client = GeminiClient()