from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    app_env: str = "production"
    public_base_url: str = ""

    plivo_auth_id: str = ""
    plivo_auth_token: str = ""
    plivo_phone_number: str = ""

    google_api_key: str = ""
    n8n_end_webhook_url: str = ""
    n8n_turn_webhook_url: str = ""

    client_config_dir: str = "app/config/clients"
    data_dir: str = "data"
    log_level: str = "INFO"

    gemini_audio_model: str = "models/gemini-2.5-flash-native-audio-preview-09-2025"
    gemini_text_model: str = "gemini-2.0-flash"
    audio_mode: str = "plivo"
    audio_strict: bool = True
    use_gemini_audio_cache: bool = False
    prewarm_on_startup: bool = False
    default_voice: str = "Puck"

    @property
    def client_config_path(self) -> Path:
        return Path(self.client_config_dir)

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir)

    @property
    def plivo_answer_url(self) -> str:
        return f"{self.public_base_url}/plivo/answer"

    @property
    def plivo_input_url(self) -> str:
        return f"{self.public_base_url}/plivo/input"

    @property
    def plivo_callback_url(self) -> str:
        return f"{self.public_base_url}/plivo/callback"


settings = Settings()
