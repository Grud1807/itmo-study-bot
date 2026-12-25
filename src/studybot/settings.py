import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    bot_token: str
    owner_id: int
    database_path: Path
    timezone: str
    digest_time: str
    lms_ical_url: str
    futoke_ical_url: str
    telegram_api_id: int
    telegram_api_hash: str
    telegram_session_path: str
    telegram_folder_name: str

    @classmethod
    def from_env(cls) -> "Settings":
        _load_dotenv(Path(".env"))
        owner = os.getenv("TELEGRAM_OWNER_ID", "0").strip()
        api_id = os.getenv("TELEGRAM_API_ID", "0").strip()
        return cls(
            bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            owner_id=int(owner or 0),
            database_path=Path(os.getenv("DATABASE_PATH", "./data/studybot.sqlite3")),
            timezone=os.getenv("TIMEZONE", "Europe/Moscow"),
            digest_time=os.getenv("DAILY_DIGEST_TIME", "08:00"),
            lms_ical_url=os.getenv("LMS_ICAL_URL", "").strip(),
            futoke_ical_url=os.getenv("FUTOKE_ICAL_URL", "").strip(),
            telegram_api_id=int(api_id or 0),
            telegram_api_hash=os.getenv("TELEGRAM_API_HASH", "").strip(),
            telegram_session_path=os.getenv("TELEGRAM_SESSION_PATH", "./data/itmo_telegram"),
            telegram_folder_name=os.getenv("TELEGRAM_FOLDER_NAME", "ИТМО"),
        )
