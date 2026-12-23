"""Application configuration loaded from environment variables."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for WLED Calendar."""

    wled_host: str = "192.168.68.200"
    db_path: str = "./data/wled_calendar.db"
    port: int = 8000
    timezone: str = "America/Boise"
    default_lat: float = 43.45
    default_lon: float = -112.03
    http_timeout: float = 10.0
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""
    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:8000,http://127.0.0.1:8000,"
        "https://localhost,https://wled-calendar.local,http://wled-calendar.local"
    )
    api_token: str = ""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
