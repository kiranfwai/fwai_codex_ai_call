from __future__ import annotations

import base64
from typing import Optional

import httpx
from xml.etree.ElementTree import Element, SubElement, tostring

from .settings import settings


class PlivoClient:
    def __init__(self) -> None:
        self.auth_id = settings.plivo_auth_id
        self.auth_token = settings.plivo_auth_token
        self.base_url = f"https://api.plivo.com/v1/Account/{self.auth_id}"

    def _auth_header(self) -> str:
        token = f"{self.auth_id}:{self.auth_token}".encode("utf-8")
        return base64.b64encode(token).decode("utf-8")

    async def make_call(self, to_number: str, answer_url: str, callback_url: str) -> dict:
        url = f"{self.base_url}/Call/"
        payload = {
            "from": settings.plivo_phone_number,
            "to": to_number,
            "answer_url": answer_url,
            "answer_method": "POST",
            "callback_url": callback_url,
            "callback_method": "POST",
        }
        headers = {"Authorization": f"Basic {self._auth_header()}"}
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            return response.json()

    async def hangup_call(self, call_uuid: str) -> None:
        url = f"{self.base_url}/Call/{call_uuid}/"
        headers = {"Authorization": f"Basic {self._auth_header()}"}
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.delete(url, headers=headers)
            response.raise_for_status()


plivo_client = PlivoClient()


def build_get_input_response(
    prompt: str,
    action_url: str,
    voice: Optional[str] = None,
    language: str = "en-IN",
    speech_timeout: str = "auto",
    input_timeout: int = 7,
    audio_url: Optional[str] = None,
) -> str:
    response = Element("Response")
    get_input = SubElement(
        response,
        "GetInput",
        {
            "action": action_url,
            "method": "POST",
            "inputType": "speech",
            "language": language,
            "speechTimeout": speech_timeout,
            "timeout": str(input_timeout),
        },
    )
    if audio_url:
        play = SubElement(get_input, "Play")
        play.text = audio_url
    else:
        speak_attrs = {"language": language}
        if voice:
            speak_attrs["voice"] = voice
        speak = SubElement(get_input, "Speak", speak_attrs)
        speak.text = prompt
    return tostring(response, encoding="utf-8").decode("utf-8")


def build_speak_response(
    prompt: str,
    voice: Optional[str] = None,
    language: str = "en-IN",
    audio_url: Optional[str] = None,
) -> str:
    response = Element("Response")
    if audio_url:
        play = SubElement(response, "Play")
        play.text = audio_url
    else:
        speak_attrs = {"language": language}
        if voice:
            speak_attrs["voice"] = voice
        speak = SubElement(response, "Speak", speak_attrs)
        speak.text = prompt
    return tostring(response, encoding="utf-8").decode("utf-8")


def build_hangup_response(
    prompt: str,
    voice: Optional[str] = None,
    language: str = "en-IN",
    audio_url: Optional[str] = None,
) -> str:
    response = Element("Response")
    if audio_url:
        play = SubElement(response, "Play")
        play.text = audio_url
    elif prompt:
        speak_attrs = {"language": language}
        if voice:
            speak_attrs["voice"] = voice
        speak = SubElement(response, "Speak", speak_attrs)
        speak.text = prompt
    SubElement(response, "Hangup")
    return tostring(response, encoding="utf-8").decode("utf-8")
