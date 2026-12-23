from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, read from GRABBELKISTE_* environment variables."""

    model_config = SettingsConfigDict(env_prefix="GRABBELKISTE_")

    config_dir: Path = Path("config")
    # Built frontend. Unset during development, where Vite serves it.
    static_dir: Path | None = None
    # Only turn this off on a trusted network: every visitor gets full access.
    auth_enabled: bool = True
    host: str = "0.0.0.0"
    port: int = 8789

    igdb_url: str = "https://api.igdb.com/v4"
    igdb_login_url: str = "https://id.twitch.tv/oauth2/token"
    igdb_image_url: str = "https://images.igdb.com/igdb/image/upload"
    tgdb_url: str = "https://api.thegamesdb.net"

    @property
    def database(self) -> Path:
        return self.config_dir.resolve() / "grabbelkiste.db"

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.database}"

    @property
    def covers_dir(self) -> Path:
        return self.config_dir / "covers"
