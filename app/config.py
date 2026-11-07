from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

REPO_ROOT = Path(__file__).resolve().parent.parent
SECRETS_DIR = REPO_ROOT / "secrets"
CONFIG_DIR = REPO_ROOT / "config"

GOOGLE_CREDENTIALS_PATH = SECRETS_DIR / "google_credentials.json"
GOOGLE_TOKEN_PATH = SECRETS_DIR / "google_token.json"

DEVICES_CONFIG_PATH = CONFIG_DIR / "devices.json"
DEVICES_EXAMPLE_CONFIG_PATH = CONFIG_DIR / "devices.example.json"
CALENDAR_PREFS_PATH = CONFIG_DIR / "calendar_prefs.json"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    bean_location: str = "Unconfigured"
    bean_latitude: float = 0.0
    bean_longitude: float = 0.0
    bean_timezone: str = "UTC"
    bean_units: str = "fahrenheit"

    bean_device_poll_interval: int = 10
    bean_tuya_discovery_timeout: float = Field(default=10, ge=1, le=30)
    bean_tuya_recovery_cooldown: float = Field(default=30, ge=1)
    bean_weather_cache_minutes: int = 10
    bean_assistant_enabled: bool = False
    bean_assistant_timeout: float = Field(default=30, ge=1, le=60)
    bean_voice_enabled: bool = False
    bean_stt_model: Path = REPO_ROOT / "models" / "whisper-tiny.en"
    bean_tts_model: Path = REPO_ROOT / "models" / "en_US-ljspeech-medium.onnx"
    bean_tts_pitch_semitones: float = Field(default=3, ge=-6, le=6)
    bean_tts_speed: float = Field(default=1.7, ge=0.75, le=2)
    bean_voice_timeout: float = Field(default=45, ge=1, le=90)
    bean_wake_model: Path = REPO_ROOT / "models" / "vosk-model-small-en-us-0.15"


settings = Settings()
