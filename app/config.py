import os
import secrets
from pathlib import Path

DATA_DIR = Path(os.environ.get("POD_DATA_DIR", "./data")).resolve()
FILES_DIR = DATA_DIR / "files"
ORIGINALS_DIR = FILES_DIR / "originals"
THUMBS_DIR = FILES_DIR / "thumbs"
PREVIEWS_DIR = FILES_DIR / "previews"
SAMPLES_DIR = FILES_DIR / "samples"
DB_PATH = DATA_DIR / "pod.db"

APP_VERSION = os.environ.get("APP_VERSION", "dev")
MAX_UPLOAD_MB = int(os.environ.get("POD_MAX_UPLOAD_MB", "200"))
THUMB_SIZE = 400
PREVIEW_SIZE = 1600

# Secure cookies only when served over HTTPS (set POD_SECURE_COOKIES=1 behind a TLS proxy).
SECURE_COOKIES = os.environ.get("POD_SECURE_COOKIES", "0") == "1"


def parse_origins(raw: str) -> frozenset[str]:
    """Comma separated origins such as "https://pod.example.com, http://nas:8380", normalised."""
    return frozenset(o.strip().rstrip("/").lower() for o in raw.split(",") if o.strip())


# Origins that may send forms to the app (CSRF check). Empty: the scheme and host each request was made to.
# Set it when a reverse proxy rewrites the Host header, e.g. POD_TRUSTED_ORIGINS=https://pod.example.com.
TRUSTED_ORIGINS = parse_origins(os.environ.get("POD_TRUSTED_ORIGINS", ""))

FONTS = [
    "DejaVu Sans",
    "DejaVu Serif",
    "DejaVu Sans Mono",
    "Liberation Sans",
    "Liberation Serif",
    "Liberation Mono",
]


def ensure_dirs() -> None:
    for d in (DATA_DIR, ORIGINALS_DIR, THUMBS_DIR, PREVIEWS_DIR, SAMPLES_DIR):
        d.mkdir(parents=True, exist_ok=True)


def secret_key() -> str:
    """Session secret: from env, else persisted in the data dir so sessions survive restarts."""
    env = os.environ.get("POD_SECRET_KEY")
    if env:
        return env
    ensure_dirs()
    path = DATA_DIR / "secret.key"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(48))
        path.chmod(0o600)
    return path.read_text().strip()
