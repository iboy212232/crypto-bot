"""Bot entry on Android (Chaquopy): sets up the phone environment and starts dex_bot.

configure() must run BEFORE importing dex_bot: modules read env at import.
"""
import importlib
import logging
import os
import re
import sys
import threading

LOG_MAX_BYTES = 2 * 1024 * 1024

DATA_FILES = {
    "ENV_FILE": ".env",
    "DEX_STATE_FILE": "dex_state.json",
    "DEX_TRADES_FILE": "dex_trades.csv",
    "DEX_LIVE_TRADES_FILE": "dex_live_trades.csv",
    "DEX_MEMORY_STATE": "dex_memory.json",
    "DEX_MEMORY_LOG": "dex_memory.jsonl",
    "DEX_EXECUTION_FILE": "dex_execution.jsonl",
    "CRYPTBOT_DB_PATH": "ml_events.sqlite3",
    "DEX_LEDGER_DB": "trades.sqlite3",
}

# profile "phone": defaults only, the user .env takes precedence
PHONE_DEFAULTS = {
    "POSITION_TICK_SEC": "10",
}

# v1 does not trade real funds, whatever .env says
FORCED = {"LIVE_MODE": "quote", "LIVE_CONFIRM": "", "CRYPTOBOT_ANDROID": "1",
          "COPY_LIVE_ENABLED": "NO", "COPY_DECISION_ENABLED": "false",
          "SHADOW_ENABLED": "true", "WALLET_PRIVATE_KEY": "", "SOLANA_KEYPAIR_PATH": "",
          "DATABASE_URL": "", "MARKET_DATA_DATABASE_URL": ""}


_SENSITIVE = re.compile(
    r"https?://[^\s]+|(?:bearer\s+|(?:api[_-]?key|access_token|[?&]token|password|secret|authorization)[\"']?\s*[:=]\s*).+",
    re.IGNORECASE,
)


def redact(text):
    for name in ("JUPITER_API_KEY", "DEXSCREENER_API_KEY", "RUGCHECK_API_KEY",
                 "X_BEARER_TOKEN", "AI_ADVISOR_KEY", "SOLANA_RPC"):
        value = os.getenv(name)
        if value:
            text = text.replace(value, "[hidden]")
    return _SENSITIVE.sub("[hidden]", text)


class PhoneLogFormatter(logging.Formatter):
    """Tag Android entries at their source. Keep third-party logger names out of the UI."""

    def format(self, record):
        origin = f"{record.name}.{record.module}.{record.funcName}".lower()
        for module, signals in (
            ("rugcheck", ("rugcheck",)),
            ("rpc", ("rpc",)),
            ("risk", ("risk", "hard_limit", "kill_switch", "drawdown")),
            ("scanner", ("scan", "gecko", "dexscreener", "fetch_pools")),
            ("executor", ("shadow_wallet", "jupiter", "_entries", "_entry", "_sell",
                          "_buy", "_close_position", "execution", "_exit")),
            ("ml", ("ml_base", "strategy_learner", "predict", "ai_advisor")),
        ):
            if any(signal in origin for signal in signals):
                break
        else:
            module = "bot"
        record.phone_module = module
        return super().format(record)


class BotLog:
    """One stream for logging and print. faulthandler needs a fixed descriptor."""

    def __init__(self, path):
        self.path = path
        self.stream = open(path, "a", encoding="utf-8", buffering=1)
        self.lock = threading.Lock()

    def fileno(self):
        return self.stream.fileno()

    def flush(self):
        self.stream.flush()

    def write(self, text):
        with self.lock:
            self.stream.write(redact(text))
            if self.stream.tell() > LOG_MAX_BYTES:
                self.flush()
                _trim_log(self.path)
        return len(text)


def _trim_log(path):
    if not os.path.exists(path) or os.path.getsize(path) <= LOG_MAX_BYTES:
        return
    with open(path, "rb") as fh:
        fh.seek(-LOG_MAX_BYTES // 2, os.SEEK_END)
        tail = fh.read()
    with open(path, "wb") as fh:
        fh.write(tail if b"\n" not in tail[:-1] else tail.partition(b"\n")[2])


def configure(data_dir, trim=True):
    """Sets the paths and mode. Returns the log path."""
    from dotenv import load_dotenv

    for name, filename in DATA_FILES.items():
        os.environ[name] = os.path.join(data_dir, filename)
    load_dotenv(os.environ["ENV_FILE"])   # before the profile, so that .env wins
    for name, value in PHONE_DEFAULTS.items():
        os.environ.setdefault(name, value)
    os.environ.update(FORCED)             # load_dotenv in the modules does not override the ones already set
    log_path = os.path.join(data_dir, "bot.log")
    if trim:
        _trim_log(log_path)
    return log_path


_settings_changed = False


def settings_changed():
    global _settings_changed
    _settings_changed = True


def _engine():
    """The position screen may have loaded the engine before settings were saved."""
    global _settings_changed
    if _settings_changed:
        # We change constants only at startup, never in a running engine.
        for name in ("ai_advisor", "x_verify", "jupiter_exec", "dex_bot"):
            if name in sys.modules:
                importlib.reload(sys.modules[name])
        _settings_changed = False
    import dex_bot
    if dex_bot.LIVE_MODE != "quote":
        raise RuntimeError("Android supports only quote mode")
    return dex_bot


def run_bot(data_dir, service=None):
    log_path = configure(data_dir)
    os.chdir(data_dir)   # relative paths (the defaults in the modules) land in the app data
    # Chaquopy streams have no fileno(), and faulthandler in the bot loop requires it.
    sys.stdout = sys.stderr = BotLog(log_path)
    # the screen may have imported dex_bot earlier (the same process): redirect logs to a file
    handler = logging.StreamHandler()
    handler.setFormatter(PhoneLogFormatter("%(asctime)s %(levelname)s [%(phone_module)s] %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    try:
        import numpy, pandas, sklearn   # noqa: E401,F401 - checking the ML libraries on the phone
        print(f"ML: numpy {numpy.__version__}, pandas {pandas.__version__}, sklearn {sklearn.__version__}")
    except Exception as e:
        print(f"ML: libraries unavailable: {e}")
    engine = _engine()
    if service is not None:
        engine.mobile_notify = service.onBotEvent
    engine.main()
