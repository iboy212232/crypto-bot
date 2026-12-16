"""Copy-trading signals from a Helius `raw` webhook."""

import hmac
import json
import logging
import os
import queue
import re
import socket
import threading
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable
from urllib.parse import parse_qs, urlsplit

import requests

log = logging.getLogger("dexbot")

MAX_BODY = 5 * 1024 * 1024
QUEUE_SIZE = 1000
MAX_CONNECTIONS = 64  # each costs a handler and a timer thread
# The socket timeout alone lets a byte-by-byte client stay forever.
HEADER_DEADLINE_SEC = 3.0  # until authorised, so strangers cannot hold the slots
DEADLINE_SEC = 30.0  # authorised request


def api_key(rpc_url: str) -> str | None:
    """The `api-key` of a Helius RPC URL; None for any other host."""
    try:
        url = urlsplit(rpc_url)
        if not (url.hostname or "").endswith(".helius-rpc.com"):
            return None
    except ValueError:
        return None
    return parse_qs(url.query).get("api-key", [None])[0]


def ensure_active(webhook_id: str, key: str) -> str:
    """Re-enable the webhook if Helius disabled it: "active", "enabled", "unknown" or "error"."""
    if not re.fullmatch(r"[A-Za-z0-9-]+", webhook_id):  # it becomes part of the URL path
        log.warning("webhook: niepoprawny HELIUS_WEBHOOK_ID")
        return "error"
    url = f"https://mainnet.helius-rpc.com/v0/webhooks/{webhook_id}"
    # No redirects: the key travels in the query string.
    options = {"params": {"api-key": key}, "timeout": 10, "allow_redirects": False}
    try:
        response = requests.get(url, **options)
        if response.status_code == 200:
            body = response.json()
            active = body.get("active") if isinstance(body, dict) else None
            if active is True:
                return "active"
            if active is not False:
                log.warning("webhook: stan unknown, brak pola active w odpowiedzi")
                return "unknown"
            response = requests.patch(url, json={"active": True}, **options)
            if response.status_code == 200:
                log.info("webhook: włączony ponownie")
                return "enabled"
        log.warning(f"webhook: sprawdzenie nieudane, HTTP {response.status_code}")
    except (requests.RequestException, ValueError) as e:  # type only: the message carries the URL and key
        log.warning(f"webhook: sprawdzenie nieudane: {type(e).__name__}")
    return "error"


def signature(tx: dict) -> str | None:
    try:
        return tx["transaction"]["signatures"][0] or None
    except (KeyError, IndexError, TypeError):
        return None


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # per socket read

    def setup(self):
        super().setup()
        self._start_deadline(HEADER_DEADLINE_SEC)

    def _start_deadline(self, seconds):
        self._deadline = threading.Timer(seconds, self._cut)
        self._deadline.daemon = True
        self._deadline.start()

    def finish(self):
        self._deadline.cancel()
        super().finish()

    def _cut(self):
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # already closed

    def log_message(self, *args):
        pass  # request lines and headers stay out of the log

    def do_POST(self):
        self.send_response_only(self._accept())
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _accept(self) -> int:
        # Auth first: nothing of the body is read for a stranger.
        sent = self.headers.get("Authorization", "").encode("latin-1")
        if not hmac.compare_digest(sent, self.server.secret):
            self.server.rejected += 1
            return 401
        self._deadline.cancel()
        self._start_deadline(DEADLINE_SEC)
        if self.path != "/helius":
            return 404
        length = self.headers.get("Content-Length")
        if length is None:
            return 411
        if not length.isdecimal() or len(length) > 12:
            return 400
        if int(length) > MAX_BODY:
            return 413
        try:
            items = json.loads(self.rfile.read(int(length)))
        except (ValueError, RecursionError):
            return 400
        if not isinstance(items, list):
            return 400
        for n, item in enumerate(items):
            try:
                self.server.events.put_nowait(item)
                self.server.received += 1
            except queue.Full:
                log.warning(f"webhook: kolejka pełna, pominięte transakcje: {len(items) - n}")
                break
        return 200


class _Server(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR would let a second listener take a port that is in use.
    allow_reuse_address = os.name != "nt"

    def __init__(self, *args):
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.received = self.rejected = self.signals = 0  # approximate: only read for the log line
        super().__init__(*args)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:  # no thread started, so nothing else will release
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):
        pass  # a dropped client is not worth a traceback


def serve(port: int, secret: str, handle: Callable[[dict], None], host: str = "0.0.0.0") -> ThreadingHTTPServer:
    """Receive webhook posts; `handle` gets the transactions one by one on a single thread."""
    if not secret:
        raise ValueError("empty webhook secret")
    server = _Server((host, port), Handler)
    server.secret = secret.encode()
    server.events = events = queue.Queue(maxsize=QUEUE_SIZE)

    def consume():
        while True:
            item = events.get()
            try:
                server.signals += len(handle(item) or ())
            except Exception as e:  # type only: the message may carry payload
                log.error(f"webhook: błąd obsługi transakcji: {type(e).__name__}")

    threading.Thread(target=consume, daemon=True, name="webhook-consumer").start()
    threading.Thread(target=server.serve_forever, daemon=True, name="webhook-http").start()
    return server


_ages: list[float] = []  # seconds from block time to delivery, per watched-wallet change since the last report


def report(server, interval: float = 600.0) -> None:
    """Log the counters every `interval` seconds: a quiet webhook looks different from a broken one."""
    last = (0, 0, 0)
    while True:
        time.sleep(interval)
        now = (server.received, server.rejected, server.signals)
        ages = _ages[:]
        del _ages[:len(ages)]
        ages.sort()
        age = f"wiek zdarzenia mediana {ages[len(ages) // 2]:.0f} s, max {ages[-1]:.0f} s" if ages else "brak zmian"
        log.info("webhook: ostatnie %d min: transakcji %d, odrzuconych (401) %d, sygnałów %d; "
                 "zmian portfela %d, %s", interval // 60, *(a - b for a, b in zip(now, last)), len(ages), age)
        last = now


def _holdings(balances: list, owner: str) -> list[dict]:
    # Only accounts present in the transaction are seen: a partial sell from a
    # holding spread over several accounts can look like a close.
    totals = {}  # mint -> [raw amount, ui amount, decimals]
    for row in balances:
        if row.get("owner") != owner:
            continue
        token = row["uiTokenAmount"]
        total = totals.setdefault(row["mint"], [0, Decimal(0), token["decimals"]])
        total[0] += int(token["amount"])
        total[1] += Decimal(token["uiAmountString"])
    # An emptied account that stays open is not a holding.
    return [{"mint": mint, "amount": str(raw), "ui_amount": format(ui, "f"), "decimals": decimals}
            for mint, (raw, ui, decimals) in sorted(totals.items()) if raw]


def snapshots(tx: dict, watched: set[str]) -> list[tuple[dict, dict]]:
    """(previous, current) for each watched owner whose token state changed; [] on bad input."""
    try:
        meta, block_time = tx["meta"], tx["blockTime"]
        if meta.get("err") is not None or block_time is None:
            return []
        pre, post = meta["preTokenBalances"], meta["postTokenBalances"]
        owners = {row.get("owner") for row in pre + post} & watched
        pairs = []
        for owner in sorted(owners):
            before, after = _holdings(pre, owner), _holdings(post, owner)
            if before == after:
                continue
            if len(_ages) < 10000:
                _ages.append(time.time() - block_time)
            base = {"address": owner, "timestamp": block_time, "provider": "helius_webhook",
                    "data_quality": "ok", "finality_status": "confirmed"}
            pairs.append(({**base, "holdings": before},
                          {**base, "holdings": after, "latest_signature": signature(tx),
                           "latest_slot": tx.get("slot"), "block_time": block_time}))
        return pairs
    except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError) as e:  # never the payload
        log.warning(f"webhook: nie można sparsować transakcji: {type(e).__name__}")
        return []


def sync_addresses(webhook_id, key, secret, addresses):
    """Explicit replacement on the user's dedicated raw hook. Never log request data."""
    if not (key and secret and addresses and re.fullmatch(r"[A-Za-z0-9-]+", webhook_id)):
        return False
    url = f"https://mainnet.helius-rpc.com/v0/webhooks/{webhook_id}"
    opts = dict(params={"api-key": key}, timeout=10, allow_redirects=False)
    try:
        current = requests.get(url, **opts)
        if current.status_code != 200:
            return False
        hook = current.json()
        if (not isinstance(hook, dict) or hook.get("webhookType") != "raw"
                or hook.get("authHeader") != secret or not hook.get("webhookURL")):
            return False
        target = sorted(set(addresses))
        if sorted(hook.get("accountAddresses") or []) == target:
            return True
        body = {k: hook[k] for k in ("webhookURL", "webhookType", "transactionTypes",
                "authHeader", "encoding", "txnStatus", "active") if k in hook}
        body["accountAddresses"] = target
        response = requests.put(url, json=body, **opts)
        return response.status_code == 200 and sorted(response.json()["accountAddresses"]) == target
    except (requests.RequestException, ValueError, TypeError, KeyError):
        return False
