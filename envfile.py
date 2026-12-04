"""Gdzie leży .env. W kontenerze /app jest tymczasowe (znika przy odtworzeniu), więc .env
trzymamy obok DEX_STATE_FILE, czyli na wolumenie danych. Lokalnie (bez DEX_STATE_FILE) bez zmian: katalog repo."""
import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))


def env_path():
    explicit = (os.getenv("ENV_FILE") or "").strip()
    if explicit:
        return explicit
    state = (os.getenv("DEX_STATE_FILE") or "").strip()
    return os.path.join(os.path.dirname(state), ".env") if state else os.path.join(ROOT, ".env")


def load():
    """Ładuje .env; jednorazowo przenosi stary plik z katalogu repo, gdy nowego jeszcze nie ma."""
    path, old = env_path(), os.path.join(ROOT, ".env")
    if not os.path.exists(path) and path != old and os.path.exists(old):
        try:
            shutil.copy2(old, path)
            os.chmod(path, 0o600)
        except OSError:
            pass
    try:
        from dotenv import load_dotenv
        load_dotenv(path)
    except ImportError:
        pass
