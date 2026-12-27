# Crypto Bot for Android: setup on a new machine

## 1. What to install

| | Notes |
|---|---|
| Git | |
| Android Studio | in SDK Manager: Android 15 (API 35), Build-Tools, Platform-Tools |
| Python 3.10 (64-bit) | from python.org; Chaquopy looks for it via `py -3.10` |

NDK and Rust are not needed.

## 2. Get the code

```bash
git clone <repository-url> crypto-bot
```

## 3. Phone

Android 8 or newer, 64-bit. Settings → About phone → tap "Build number" 7 times, then Developer options → **USB debugging**. After connecting the cable, accept the prompt on the phone.

## 4. Build and install

1. Android Studio → Open → the `android` folder (not the repo root).
2. Wait for the Gradle sync (the first one downloads Gradle, libraries and Python). Decline the AGP upgrade suggestion.
3. Pick your phone in the top bar and press Run.

`gradlew` and its `.jar` are not in the repo. To build from a terminal, run the `wrapper` task once in the Gradle window.

## Tests

Local tests:

```bash
python -m pytest -q tests/test_android_api.py tests/test_android_entry.py tests/test_android_wallet.py tests/test_data_transfer.py
```

### Persistence and ML tests

From the repository root run `python tools/check_android_ml.py`. On Windows the persistence tests run under Python 3 in Ubuntu on WSL; on Linux they use the local Python 3. The tests use temporary databases and need, among others, `fork`, `SIGKILL` and `RLIMIT_FSIZE`.

The ML suite runs in the Python environment that launched the script. Install the project dependencies, pytest and the packages from `ml/requirements-ml.txt` in it. The script checks that the ML libraries are available before running pytest. Inside pytest, tests that need optional libraries may be skipped; a full verification should report zero skips.

## Status

- Builds and runs on Android 10, arm64. Paper mode only (the engine refuses to start in any mode other than QUOTE).
- Screens: Start, trades and charts, demo wallet and address preview, wizard, configuration, keys, AI advisor, tutorial, export, import, ML model.
- The bot runs inside the app process (a separate process is killed by DuraSpeed on MediaTek devices; Stop ends the process and reopens the screen).
- Export and import are handled by `data_transfer.py` (a zip with checksums, without `.env` and keys). Import rejects out-of-range SQLite values, and a write error in any category rolls back the database transaction. The JSONL journal is completed after commit; an abrupt process kill during a WAL commit does not guarantee consistency between files.
- Not implemented: a 200 MB data limit and 30-day retention, event notifications, a "train ML only while charging" switch.
- Not verified: an overnight run with the screen off, other devices.

## What to check after the first run

- In the log: the line `ML: numpy ...`, then `Start dex_bot (QUOTE` and subsequent scans.
- Stop from the app and from the notification; after stopping, the screen shows "Bot stopped".
- Overnight with the screen off (first enable "Background activity without battery optimisation").

## Documents

- Design: `docs/superpowers/specs/2026-12-14-android-port-design.md`
- Stage 1 plan: `docs/superpowers/plans/2026-12-14-android-port-m1.md`
- Mockups: `docs/design/android/`
