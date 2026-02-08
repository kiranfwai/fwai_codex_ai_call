from __future__ import annotations

import asyncio
import base64
import json
import time
import audioop
from dataclasses import dataclass
from typing import Any, Dict, Optional

import httpx
import websockets
from fastapi import WebSocket

from .ack import select_ack
from .config_loader import ClientConfig
from .flow_engine import FlowEngine
from .objection import detect_objection, interest_delta, is_goodbye
from .plivo_client import plivo_client
from .session_store import Session, SessionStore
from .settings import settings


@dataclass
class StreamState:
    awaiting_user: bool = False
    expecting_output: bool = False
    pending_transcript: str = ""
    last_transcript_time: float = 0.0
    transcript_task: Optional[asyncio.Task] = None
    silence_task: Optional[asyncio.Task] = None
    pending_hangup: bool = False
    stream_id: str = ""
    input_rate: int = 16000
    user_speaking: bool = False


class GeminiLiveStream:
    def __init__(
        self,
        session: Session,
        config: ClientConfig,
        store: SessionStore,
        context: Dict[str, Any],
    ) -> None:
        self.session = session
        self.config = config
        self.store = store
        self.context = context
        self.flow = FlowEngine(config, context)
        self.state = StreamState()
        self.plivo_ws: Optional[WebSocket] = None
        self.gemini_ws: Optional[websockets.WebSocketClientProtocol] = None
        self._closed = False

    async def run(self, plivo_ws: WebSocket) -> None:
        self.plivo_ws = plivo_ws
        await self._connect_gemini()
        plivo_task = asyncio.create_task(self._plivo_loop())
        gemini_task = asyncio.create_task(self._gemini_loop())
        done, pending = await asyncio.wait(
            {plivo_task, gemini_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        await self._close()

    async def _connect_gemini(self) -> None:
        url = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
        headers = {"x-goog-api-key": settings.google_api_key}
        self.gemini_ws = await websockets.connect(
            url,
            additional_headers=headers,
            ping_interval=20,
            ping_timeout=20,
        )
        await self._send_setup()

    async def _send_setup(self) -> None:
        system_text = self.config.base_prompt or ""
        system_text = (
            system_text
            + "\nYou must only speak the exact text sent by the client."
            + "\nDo not add words. Do not answer user speech unless the client sends text."
        ).strip()
        setup = {
            "setup": {
                "model": settings.gemini_audio_model,
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {
                            "prebuiltVoiceConfig": {"voiceName": self.context.get("voice", settings.default_voice)}
                        }
                    },
                },
                "systemInstruction": {"parts": [{"text": system_text}]},
                "inputAudioTranscription": {},
            }
        }
        await self._send_to_gemini(setup)

    async def _plivo_loop(self) -> None:
        assert self.plivo_ws is not None
        async for message in self.plivo_ws.iter_text():
            data = json.loads(message)
            event = data.get("event")
            if event == "start":
                media_format = data.get("start", {}).get("mediaFormat", {})
                self.state.input_rate = int(media_format.get("sampleRate", 16000))
                self.state.stream_id = data.get("start", {}).get("streamId", "")
            elif event == "media":
                payload = data.get("media", {}).get("payload", "")
                if payload:
                    await self._handle_inbound_audio(payload)
            elif event == "stop":
                break

    async def _gemini_loop(self) -> None:
        assert self.gemini_ws is not None
        async for message in self.gemini_ws:
            resp = json.loads(message)
            if "setupComplete" in resp:
                await self._send_next_prompt(initial=True)
                continue
            if "serverContent" in resp:
                await self._handle_server_content(resp["serverContent"])

    async def _handle_server_content(self, sc: Dict[str, Any]) -> None:
        if sc.get("interrupted"):
            await self._send_clear_audio()

        if "inputTranscription" in sc:
            text = sc.get("inputTranscription", {}).get("text", "")
            if text:
                await self._schedule_transcript(text)

        model_turn = sc.get("modelTurn")
        if model_turn and self.state.expecting_output:
            parts = model_turn.get("parts", [])
            for part in parts:
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    await self._send_audio_to_plivo(inline)

        if sc.get("turnComplete"):
            self.state.expecting_output = False
            if self.state.pending_hangup:
                await self._hangup_call()

    async def _handle_inbound_audio(self, payload_b64: str) -> None:
        audio_bytes = base64.b64decode(payload_b64)
        if self.state.expecting_output and self._is_speech(audio_bytes):
            await self._send_clear_audio()
            self.state.expecting_output = False
        audio_16k = self._resample(audio_bytes, self.state.input_rate, 16000)
        msg = {
            "realtimeInput": {
                "audio": {
                    "mimeType": "audio/pcm;rate=16000",
                    "data": base64.b64encode(audio_16k).decode("utf-8"),
                }
            }
        }
        await self._send_to_gemini(msg)

    async def _schedule_transcript(self, text: str) -> None:
        self.state.pending_transcript = text
        self.state.last_transcript_time = time.time()
        if self.state.transcript_task and not self.state.transcript_task.done():
            self.state.transcript_task.cancel()
        self.state.transcript_task = asyncio.create_task(self._finalize_transcript())

    async def _finalize_transcript(self) -> None:
        await asyncio.sleep(1.0)
        if not self.state.awaiting_user:
            return
        if time.time() - self.state.last_transcript_time < 0.9:
            return
        text = self.state.pending_transcript.strip()
        if not text:
            return
        self.state.pending_transcript = ""
        await self._process_answer(text)

    async def _process_answer(self, answer_text: str) -> None:
        self.state.awaiting_user = False
        if is_goodbye(answer_text):
            farewell = "Great talking to you! Take care!"
            self.state.pending_hangup = True
            await self._send_prompt(farewell, "farewell")
            return

        await self.store.append_turn(
            self.session.session_id,
            {
                "question_id": self.session.last_question_id or "",
                "question": self.session.last_prompt or self.session.last_question_id,
                "answer": answer_text,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            },
        )
        await self._send_turn_webhook(answer_text)

        delta = interest_delta(answer_text)
        if delta:
            await self.store.adjust_interest(self.session.session_id, delta)

        objection_key = detect_objection(answer_text, self.config.objection_keywords)
        if objection_key:
            prompt = self.config.render(self.config.objections.get(objection_key, "Thanks for sharing."), self.context)
            await self._send_prompt(prompt, f"objection_{objection_key}")
            return

        prompt, question_id, next_index = self.flow.next_prompt(self.session.current_step)
        await self.store.advance_step(self.session.session_id, next_index)
        self.session.current_step = next_index

        ack = select_ack(answer_text, self.config, self.context, self.session.current_step)
        if ack:
            prompt = f"{ack} {prompt}".strip()
        await self._send_prompt(prompt, question_id)

    async def _send_next_prompt(self, initial: bool = False) -> None:
        if initial:
            prompt, question_id, next_index = self.flow.next_prompt(self.session.current_step)
            await self.store.advance_step(self.session.session_id, next_index)
            self.session.current_step = next_index
            await self._send_prompt(prompt, question_id)

    async def _send_prompt(self, prompt: str, question_id: str) -> None:
        await self.store.set_last_prompt(self.session.session_id, question_id, prompt)
        self.session.last_question_id = question_id
        self.session.last_prompt = prompt
        self.state.awaiting_user = True
        self.state.expecting_output = True
        msg = {
            "clientContent": {
                "turns": [{"role": "user", "parts": [{"text": prompt}]}],
                "turnComplete": True,
            }
        }
        await self._send_to_gemini(msg)

    async def _send_turn_webhook(self, answer_text: str) -> None:
        url = self.config.n8n_turn_webhook_url or settings.n8n_turn_webhook_url
        if not url:
            return
        payload = {
            "session_id": self.session.session_id,
            "call_uuid": self.session.call_uuid,
            "client_name": self.session.client_name,
            "phone_number": self.session.phone_number,
            "customer_name": self.session.customer_name,
            "question_id": self.session.last_question_id,
            "question": self.session.last_prompt,
            "answer": answer_text,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(url, json=payload)
        except Exception:
            return

    async def _send_audio_to_plivo(self, inline: Dict[str, Any]) -> None:
        if not self.plivo_ws:
            return
        mime = inline.get("mimeType") or inline.get("mime_type") or "audio/pcm;rate=24000"
        data_b64 = inline.get("data", "")
        if not data_b64:
            return
        payload_b64 = data_b64
        sample_rate = self._parse_rate(mime) or 24000
        if sample_rate not in {8000, 16000}:
            raw = base64.b64decode(data_b64)
            raw = self._resample(raw, sample_rate, 16000)
            sample_rate = 16000
            payload_b64 = base64.b64encode(raw).decode("utf-8")
        message = {
            "event": "playAudio",
            "media": {
                "contentType": "audio/x-l16",
                "sampleRate": sample_rate,
                "payload": payload_b64,
            },
        }
        await self.plivo_ws.send_text(json.dumps(message))

    async def _send_clear_audio(self) -> None:
        if not self.plivo_ws or not self.state.stream_id:
            return
        await self.plivo_ws.send_text(json.dumps({"event": "clearAudio", "stream_id": self.state.stream_id}))

    async def _send_to_gemini(self, payload: Dict[str, Any]) -> None:
        if not self.gemini_ws:
            return
        await self.gemini_ws.send(json.dumps(payload))

    async def _hangup_call(self) -> None:
        if not self.session.call_uuid:
            return
        try:
            await plivo_client.hangup_call(self.session.call_uuid)
        except Exception:
            pass
        await self._close()

    async def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.gemini_ws:
            await self.gemini_ws.close()
        if self.plivo_ws:
            await self.plivo_ws.close()

    @staticmethod
    def _parse_rate(mime: str) -> Optional[int]:
        if "rate=" in mime:
            try:
                return int(mime.split("rate=")[-1])
            except ValueError:
                return None
        return None

    @staticmethod
    def _resample(audio_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
        if src_rate == dst_rate:
            return audio_bytes
        return audioop.ratecv(audio_bytes, 2, 1, src_rate, dst_rate, None)[0]

    @staticmethod
    def _is_speech(audio_bytes: bytes, threshold: int = 300) -> bool:
        if len(audio_bytes) < 320:
            return False
        level = audioop.rms(audio_bytes, 2)
        return level > threshold
EOF
