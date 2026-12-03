from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./liga.db"
    secret_key: str = "cambia-esto"
    admin_password: str = "admin"
    cors_origins: str = "*"
    token_hours: int = 12


settings = Settings()
