from pathlib import Path
from typing import List
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "ConveyorGuard AI"
    app_env: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000

    mongo_uri: str = Field(
        default="mongodb://127.0.0.1:27017",
        validation_alias=AliasChoices("MONGO_URI", "MONGODB_URI"),
    )
    mongo_db_name: str = Field(
        default="conveyorguard",
        validation_alias=AliasChoices("MONGO_DB_NAME", "MONGODB_DB"),
    )

    # Serial settings
    serial_baud_rate: int = 115200
    serial_port: str = "AUTO"
    serial_reconnect_interval_sec: float = 3.0
    heartbeat_timeout_sec: float = 5.0
    command_ack_timeout_sec: float = 2.5

    # macOS USB serial discovery patterns
    serial_discovery_patterns: List[str] = [
        "/dev/cu.usbserial*",
        "/dev/cu.SLAB_USBtoUART*",
        "/dev/cu.wchusbserial*",
        "/dev/cu.usbmodem*",
    ]

    # Cybersecurity & Auth
    command_hmac_secret: str = "CHANGE_ME_COMMAND_HMAC_SECRET"
    operator_session_token: str = "CHANGE_ME_OPERATOR_SESSION_TOKEN"
    auth_username: str = "admin"
    auth_password: str = "CHANGE_ME_OPERATOR_PASSWORD"
    auth_token_ttl_hours: int = 24
    auth_enforce_api: bool = False
    cors_allowed_origins: List[str] = [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "https://ericonvierbelt-frontend.vercel.app",
        "https://eri-convierbelt-frontend.vercel.app",
    ]
    max_command_rate_per_sec: float = 5.0
    max_telemetry_rate_hz: float = 20.0

    # Optional MQTT-over-TLS
    mqtt_enabled: bool = False
    mqtt_broker_host: str = "localhost"
    mqtt_broker_port: int = 8883
    mqtt_tls_ca_cert: str = ""
    mqtt_client_cert: str = ""
    mqtt_client_key: str = ""
    mqtt_topic_prefix: str = "conveyorguard/CONVEYOR-01"

    # Hardware defaults & calibration
    device_id: str = "CONVEYOR-01"
    max_safe_rpm: float = 180.0
    min_safe_rpm: float = 20.0
    max_safe_temp_c: float = 65.0
    max_safe_vibration_rms: float = 1.8
    buzzer_active_high: bool = True
    demo_duration_ms: int = 4000

    # Directories
    datasets_dir: Path = BASE_DIR / "datasets"
    trained_models_dir: Path = BASE_DIR / "trained_models"
    generated_reports_dir: Path = BASE_DIR / "generated_reports"


settings = Settings()
settings.datasets_dir.mkdir(parents=True, exist_ok=True)
settings.trained_models_dir.mkdir(parents=True, exist_ok=True)
settings.generated_reports_dir.mkdir(parents=True, exist_ok=True)
