"""Where .env lives. In the container /app is temporary (it disappears on recreation), so .env
we keep it next to DEX_STATE_FILE, i.e. on the data volume. Locally (without DEX_STATE_FILE) unchanged: the repo directory."""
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
    """Loads .env; moves the old file once from the repo directory when the new one does not exist yet."""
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
