from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Dict
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from app.api.schemas import StartCallRequest
from app.core.config_loader import ClientConfig, ConfigError, config_loader
from app.core.ack import build_ack_combinations, select_ack
from app.core.flow_engine import FlowEngine
from app.core.audio_cache import audio_cache
from app.core.gemini_client import gemini_client
from app.core.live_stream import GeminiLiveStream
from app.core.objection import detect_objection, interest_delta, is_goodbye
from app.core.plivo_client import (
    build_get_input_response,
    build_hangup_response,
    plivo_client,
)
from app.core.session_store import SessionStore, get_session_store
from app.core.settings import settings


logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))
logger = logging.getLogger("fwai_call")

app = FastAPI()
store: SessionStore = get_session_store()


@app.on_event("startup")
async def startup() -> None:
    await store.init()
    logger.info("session_store_ready")
    if settings.prewarm_on_startup:
        await _prewarm_audio_cache()


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.post("/webhooks/start_call")
async def start_call(payload: StartCallRequest) -> JSONResponse:
    try:
        config = config_loader.load(payload.client_name)
    except ConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if not settings.public_base_url:
        raise HTTPException(status_code=500, detail="PUBLIC_BASE_URL is not set")
    if not settings.plivo_auth_id or not settings.plivo_auth_token or not settings.plivo_phone_number:
        raise HTTPException(status_code=500, detail="Plivo credentials are not set")
    if _audio_mode_gemini() or _audio_mode_gemini_live():
        if not settings.google_api_key:
            raise HTTPException(status_code=500, detail="GOOGLE_API_KEY is not set for Gemini audio mode")
        raise HTTPException(status_code=500, detail="GOOGLE_API_KEY is not set for Gemini audio mode")

    session_id = str(uuid.uuid4())
    customer_name = payload.customer_name or "there"
    await store.create_session(session_id, config.client_name, payload.phone_number, customer_name)

    if _audio_mode_gemini():
        context = {**config.defaults, "customer_name": customer_name}
        voice_name = context.get("voice", settings.default_voice)
        prompts = _collect_prompts(config, context)
        if prompts:
            ok = await _ensure_audio_ready(prompts, voice_name)
            if not ok:
                raise HTTPException(status_code=502, detail="Gemini audio generation failed")

    query = urlencode({"session_id": session_id, "client_name": config.client_name})
    answer_url = f"{settings.plivo_answer_url}?{query}"
    callback_url = settings.plivo_callback_url

    plivo_response = await plivo_client.make_call(payload.phone_number, answer_url, callback_url)
    logger.info("call_initiated", extra={"session_id": session_id})

    return JSONResponse({"session_id": session_id, "plivo": plivo_response})


@app.post("/plivo/answer")
async def plivo_answer(request: Request) -> PlainTextResponse:
    params = dict(request.query_params)
    session_id = params.get("session_id")
    client_name = params.get("client_name")
    if not session_id or not client_name:
        raise HTTPException(status_code=400, detail="missing session_id or client_name")

    form = await request.form()
    call_uuid = form.get("CallUUID") or form.get("CallUuid") or ""

    try:
        session = await store.get_by_session_id(session_id)
        config = config_loader.load(client_name)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if call_uuid and session.call_uuid != call_uuid:
        await store.attach_call_uuid(session_id, call_uuid)

    context = {**config.defaults, "customer_name": session.customer_name}
    if _audio_mode_gemini_live():
        stream_url = _stream_url(session_id)
        status_url = f"{settings.public_base_url}/plivo/stream-status"
        xml = _build_stream_xml(stream_url, status_url)
        return PlainTextResponse(xml, media_type="application/xml")

    flow = FlowEngine(config, context)
    prompt, question_id, next_index = flow.next_prompt(session.current_step)

    await store.advance_step(session_id, next_index)
    await store.set_last_prompt(session_id, question_id, prompt)

    action_query = urlencode(
        {
            "session_id": session_id,
            "client_name": client_name,
            "question_id": question_id,
        }
    )
    action_url = f"{settings.plivo_input_url}?{action_query}"
    voice_name = context.get("voice", settings.default_voice)
    plivo_voice = _plivo_voice(voice_name)

    audio_url = await _get_audio_url(prompt, voice_name)
    if _audio_mode_gemini() and not audio_url:
        logger.warning("missing_audio_prompt", extra={"session_id": session_id})
        return PlainTextResponse(build_hangup_response("", audio_url=None), media_type="application/xml")
    xml = build_get_input_response(prompt, action_url, voice=plivo_voice, audio_url=audio_url)
    return PlainTextResponse(xml, media_type="application/xml")


@app.websocket("/plivo/stream/{session_id}")
async def plivo_stream(websocket: WebSocket, session_id: str) -> None:
    await websocket.accept()
    try:
        session = await store.get_by_session_id(session_id)
        config = config_loader.load(session.client_name)
    except Exception:
        await websocket.close()
        return
    context = {**config.defaults, "customer_name": session.customer_name}
    streamer = GeminiLiveStream(session, config, store, context)
    try:
        await streamer.run(websocket)
    except WebSocketDisconnect:
        return


@app.post("/plivo/input")
async def plivo_input(request: Request) -> PlainTextResponse:
    params = dict(request.query_params)
    session_id = params.get("session_id")
    client_name = params.get("client_name")
    question_id = params.get("question_id", "")
    if not session_id or not client_name:
        raise HTTPException(status_code=400, detail="missing session_id or client_name")

    form = await request.form()
    speech = (form.get("Speech") or form.get("speech") or "").strip()
    digits = (form.get("Digits") or form.get("digits") or "").strip()
    answer_text = speech or digits

    try:
        session = await store.get_by_session_id(session_id)
        config = config_loader.load(client_name)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    context = {**config.defaults, "customer_name": session.customer_name}

    if not answer_text:
        count = await store.increment_no_input(session_id)
        retry_prompt = (
            "Sorry, I did not catch that. Could you please repeat?"
            if count < 2
            else "I did not hear anything. If you want to end the call, just say goodbye."
        )
        voice_name = context.get("voice", settings.default_voice)
        plivo_voice = _plivo_voice(voice_name)
        audio_url = await _get_audio_url(retry_prompt, voice_name)
        action_query = urlencode({"session_id": session_id, "client_name": client_name, "question_id": question_id})
        action_url = f"{settings.plivo_input_url}?{action_query}"
        if _audio_mode_gemini() and not audio_url:
            logger.warning("missing_audio_retry", extra={"session_id": session_id})
            return PlainTextResponse(build_hangup_response("", audio_url=None), media_type="application/xml")
        xml = build_get_input_response(retry_prompt, action_url, voice=plivo_voice, audio_url=audio_url)
        return PlainTextResponse(xml, media_type="application/xml")

    await store.reset_no_input(session_id)

    if is_goodbye(answer_text):
        await store.set_status(session_id, "completed")
        farewell = "Great talking to you! Take care!"
        voice_name = context.get("voice", settings.default_voice)
        plivo_voice = _plivo_voice(voice_name)
        audio_url = await _get_audio_url(farewell, voice_name)
        if _audio_mode_gemini() and not audio_url:
            logger.warning("missing_audio_farewell", extra={"session_id": session_id})
            return PlainTextResponse(build_hangup_response("", audio_url=None), media_type="application/xml")
        xml = build_hangup_response(farewell, voice=plivo_voice, audio_url=audio_url)
        return PlainTextResponse(xml, media_type="application/xml")

    await store.append_turn(
        session_id,
        {
            "question_id": question_id,
            "question": session.last_prompt or question_id,
            "answer": answer_text,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )
    if _resolve_turn_webhook(config):
        asyncio.create_task(
            _send_turn_webhook(
                session_id,
                question_id,
                session.last_prompt or question_id,
                answer_text,
            )
        )

    delta = interest_delta(answer_text)
    if delta:
        await store.adjust_interest(session_id, delta)

    objection_key = detect_objection(answer_text, config.objection_keywords)
    if objection_key:
        objection_text = config.objections.get(objection_key, "Thanks for sharing.")
        prompt = config.render(objection_text, context)
        await store.set_last_prompt(session_id, f"objection_{objection_key}", prompt)
        voice_name = context.get("voice", settings.default_voice)
        plivo_voice = _plivo_voice(voice_name)
        audio_url = await _get_audio_url(prompt, voice_name)
        action_query = urlencode({"session_id": session_id, "client_name": client_name, "question_id": f"objection_{objection_key}"})
        action_url = f"{settings.plivo_input_url}?{action_query}"
        if _audio_mode_gemini() and not audio_url:
            logger.warning("missing_audio_objection", extra={"session_id": session_id})
            return PlainTextResponse(build_hangup_response("", audio_url=None), media_type="application/xml")
        xml = build_get_input_response(prompt, action_url, voice=plivo_voice, audio_url=audio_url)
        return PlainTextResponse(xml, media_type="application/xml")

    flow = FlowEngine(config, context)
    prompt, next_question_id, next_index = flow.next_prompt(session.current_step)
    ack = select_ack(answer_text, config, context, session.current_step)
    if ack:
        prompt = f"{ack} {prompt}".strip()
    await store.advance_step(session_id, next_index)
    await store.set_last_prompt(session_id, next_question_id, prompt)
    voice_name = context.get("voice", settings.default_voice)
    plivo_voice = _plivo_voice(voice_name)
    audio_url = await _get_audio_url(prompt, voice_name)

    action_query = urlencode({"session_id": session_id, "client_name": client_name, "question_id": next_question_id})
    action_url = f"{settings.plivo_input_url}?{action_query}"
    if _audio_mode_gemini() and not audio_url:
        logger.warning("missing_audio_next_prompt", extra={"session_id": session_id})
        return PlainTextResponse(build_hangup_response("", audio_url=None), media_type="application/xml")
    xml = build_get_input_response(prompt, action_url, voice=plivo_voice, audio_url=audio_url)
    return PlainTextResponse(xml, media_type="application/xml")


@app.post("/plivo/callback")
async def plivo_callback(request: Request) -> JSONResponse:
    form = await request.form()
    return await _handle_plivo_end(form)


@app.post("/plivo/hangup")
async def plivo_hangup(request: Request) -> JSONResponse:
    form = await request.form()
    return await _handle_plivo_end(form)


@app.post("/plivo/stream-status")
async def plivo_stream_status(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


async def _handle_plivo_end(form) -> JSONResponse:
    call_uuid = form.get("CallUUID") or form.get("CallUuid")
    call_status = (form.get("CallStatus") or form.get("call_status") or "").lower()
    call_duration = form.get("CallDuration") or form.get("call_duration")
    bill_duration = form.get("BillDuration") or form.get("bill_duration")
    hangup_cause = form.get("HangupCause") or form.get("hangup_cause")
    from_number = form.get("From") or form.get("from")
    to_number = form.get("To") or form.get("to")

    if not call_uuid:
        return JSONResponse({"status": "ignored"})

    session = await store.get_by_call_uuid(call_uuid)
    if not session:
        return JSONResponse({"status": "unknown_call"})

    if call_status in {"completed", "hangup", "ended"}:
        await store.set_status(session.session_id, "completed")
        try:
            summary = await gemini_client.summarize(session.transcript)
            if summary:
                await store.set_summary(session.session_id, summary)
        except Exception as exc:
            logger.warning("summary_failed", extra={"error": str(exc)})
        await _send_n8n_end_webhook(
            session.session_id,
            call_status,
            {
                "call_duration": call_duration,
                "bill_duration": bill_duration,
                "hangup_cause": hangup_cause,
                "from_number": from_number,
                "to_number": to_number,
            },
        )
        logger.info("call_completed", extra={"session_id": session.session_id})

    return JSONResponse({"status": "ok"})


async def _send_n8n_end_webhook(session_id: str, call_status: str, stats: Dict[str, str | None]) -> None:
    session = await store.get_by_session_id(session_id)
    try:
        config = config_loader.load(session.client_name)
    except ConfigError:
        config = None
    webhook_url = _resolve_end_webhook(config)
    if not webhook_url:
        return
    payload = {
        "session_id": session.session_id,
        "call_uuid": session.call_uuid,
        "client_name": session.client_name,
        "phone_number": session.phone_number,
        "customer_name": session.customer_name,
        "status": call_status,
        "interest_score": session.interest_score,
        "interest_label": _interest_label(session.interest_score),
        "transcript": session.transcript,
        "summary": session.summary,
        "updated_at": session.updated_at,
    }
    payload.update(stats or {})
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            await client.post(webhook_url, json=payload)
    except Exception as exc:
        logger.warning("n8n_end_webhook_failed", extra={"error": str(exc)})


async def _send_turn_webhook(session_id: str, question_id: str, question: str, answer: str) -> None:
    session = await store.get_by_session_id(session_id)
    try:
        config = config_loader.load(session.client_name)
    except ConfigError:
        config = None
    webhook_url = _resolve_turn_webhook(config)
    if not webhook_url:
        return
    payload = {
        "session_id": session.session_id,
        "call_uuid": session.call_uuid,
        "client_name": session.client_name,
        "phone_number": session.phone_number,
        "customer_name": session.customer_name,
        "question_id": question_id,
        "question": question,
        "answer": answer,
        "interest_score": session.interest_score,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(webhook_url, json=payload)
    except Exception as exc:
        logger.warning("n8n_turn_webhook_failed", extra={"error": str(exc)})


def _interest_label(score: int) -> str:
    if score >= 70:
        return "high"
    if score >= 40:
        return "medium"
    return "low"


@app.get("/media/audio/{file_name}")
async def get_audio(file_name: str) -> FileResponse:
    audio_dir = (settings.data_path / "audio_cache").resolve()
    file_path = (audio_dir / file_name).resolve()
    if audio_dir not in file_path.parents or not file_path.exists():
        raise HTTPException(status_code=404, detail="audio not found")
    return FileResponse(file_path)


async def _get_audio_url(prompt: str, voice: str) -> str | None:
    if not settings.google_api_key or _audio_mode_gemini_live():
        return None
    require = _audio_mode_gemini()
    if not settings.use_gemini_audio_cache and not require:
        return None
    path = await audio_cache.get_or_generate(prompt, voice, require=require)
    if not path:
        return None
    return f"{settings.public_base_url}/media/audio/{path.name}"


def _plivo_voice(voice: str) -> str | None:
    if _audio_mode_gemini():
        return None
    if not voice:
        return None
    normalized = voice.strip().upper()
    if normalized in {"MAN", "WOMAN"}:
        return normalized
    if normalized in {"PUCK", "MALE", "M"}:
        return "MAN"
    if normalized in {"KORE", "FEMALE", "F"}:
        return "WOMAN"
    return None


async def _prewarm_audio_cache() -> None:
    if not settings.google_api_key:
        return
    if not settings.use_gemini_audio_cache and not _audio_mode_gemini():
        return
    config_dir = settings.client_config_path
    if not config_dir.exists():
        return
    for cfg_file in config_dir.glob("*.json"):
        try:
            config = config_loader.load(cfg_file.stem)
        except ConfigError:
            continue
        context = {**config.defaults, "customer_name": "there"}
        voice = context.get("voice", settings.default_voice)
        prompts = _collect_prompts(config, context)
        await _ensure_audio_ready(prompts, voice)


async def _prewarm_prompts(prompts: list[str], voice: str) -> None:
    await _ensure_audio_ready(prompts, voice)


def _collect_prompts(config: ClientConfig, context: Dict[str, str]) -> list[str]:
    prompts: list[str] = []
    if hasattr(config, "greeting") and config.greeting:
        prompts.append(config.render(config.greeting, context))
    question_prompts = [config.render(item.get("prompt", ""), context) for item in config.questions]
    prompts.extend([p for p in question_prompts if p])
    for item in config.sales_flow:
        prompts.append(config.render(item.get("prompt", ""), context))
    for text in config.objections.values():
        prompts.append(config.render(text, context))
    prompts.append(config.render(config.closing_prompt, context))
    prompts.append("Sorry, I did not catch that. Could you please repeat?")
    prompts.append("I did not hear anything. If you want to end the call, just say goodbye.")
    prompts.append("Great talking to you! Take care!")
    prompts.extend(build_ack_combinations(config, context, question_prompts))
    return [p for p in prompts if p]


def _audio_mode_gemini() -> bool:
    return settings.audio_mode.strip().lower() == "gemini"


def _audio_mode_gemini_live() -> bool:
    return settings.audio_mode.strip().lower() == "gemini-live"


def _stream_url(session_id: str) -> str:
    base = settings.public_base_url.replace("https://", "wss://").replace("http://", "ws://")
    return f"{base}/plivo/stream/{session_id}"


def _build_stream_xml(stream_url: str, status_url: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        f'<Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-l16;rate=16000" '
        f'statusCallbackUrl="{status_url}">{stream_url}</Stream>'
        "</Response>"
    )


def _resolve_end_webhook(config: ClientConfig | None) -> str:
    if config and config.n8n_end_webhook_url:
        return config.n8n_end_webhook_url
    return settings.n8n_end_webhook_url


def _resolve_turn_webhook(config: ClientConfig | None) -> str:
    if config and config.n8n_turn_webhook_url:
        return config.n8n_turn_webhook_url
    return settings.n8n_turn_webhook_url


async def _ensure_audio_ready(prompts: list[str], voice: str) -> bool:
    require = _audio_mode_gemini()
    strict = settings.audio_strict and require
    ok = True
    for prompt in prompts:
        if not prompt:
            continue
        path = await audio_cache.get_or_generate(prompt, voice, require=require)
        if not path:
            ok = False
            if strict:
                return False
    return ok
