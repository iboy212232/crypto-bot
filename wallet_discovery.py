"""Solana address inspection and read-only candidate discovery from Helius raw events."""
import json
import re
import threading
import time
from collections import deque

import requests
from solders.pubkey import Pubkey

import helius_webhook

SYSTEM = "11111111111111111111111111111111"
WSOL = "So11111111111111111111111111111111111111112"
BASE = {WSOL, "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"}
DEX = {
    "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",
    "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
    "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA",
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
    "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK",
    "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C",
}
TOKEN_PROGRAMS = {"TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
                  "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"}


def parse_addresses(raw):
    raw = raw.lstrip("\ufeff").strip()
    if raw.startswith(("[", "{")):
        data = json.loads(raw)
        if isinstance(data, dict):
            data = data.get("wallets", [data])
        if not isinstance(data, list):
            raise ValueError
        items = [i.get("address") if isinstance(i, dict) else i for i in data]
    else:
        items = [v for v in re.split(r"[,;\s]+", raw) if v]
        if items and items[0].lower() in ("address", "wallet", "adres"):
            items.pop(0)
    if not items or len(items) > 1000:
        raise ValueError
    for item in items:
        if not isinstance(item, str) or len(item) > 44:
            raise ValueError
        Pubkey.from_string(item)
    return list(dict.fromkeys(items))


def account_type(address, account):
    if not isinstance(account, dict):
        return "unknown"
    if account.get("executable"):
        return "program"
    if account.get("owner") in TOKEN_PROGRAMS:
        return "token"
    if not Pubkey.from_string(address).is_on_curve():
        return "off_curve"
    if account.get("owner") == SYSTEM and account.get("space") == 0:
        return "wallet"
    return "other"


def inspect_accounts(addresses, rpc):
    result = {}
    for start in range(0, len(addresses), 100):
        batch = addresses[start:start+100]
        body = {"jsonrpc": "2.0", "id": 1, "method": "getMultipleAccounts",
                "params": [batch, {"encoding": "base64", "dataSlice": {"offset": 0, "length": 0}}]}
        try:
            r = requests.post(rpc, json=body, timeout=5, allow_redirects=False)
            r.raise_for_status()
            values = r.json()["result"]["value"]
            if not isinstance(values, list) or len(values) != len(batch):
                raise ValueError
        except (requests.RequestException, ValueError, KeyError, TypeError):
            raise ValueError("RPC nie zweryfikowało kont. Spróbuj ponownie.") from None
        result.update((a, account_type(a, v)) for a, v in zip(batch, values))
    return result


def purchases(tx, watched, now):
    """Heuristic: signer receives tokens and spends a base asset in a DEX tx."""
    sig = helius_webhook.signature(tx)
    if not watched or not isinstance(sig, str) or not 0 <= now - tx["blockTime"] <= 60:
        return
    msg, meta = tx["transaction"]["message"], tx["meta"]
    if meta.get("err") is not None:
        return
    static = msg["accountKeys"]
    loaded = meta.get("loadedAddresses") or {}
    keys = static + loaded.get("writable", []) + loaded.get("readonly", [])
    instructions = list(msg["instructions"])
    for group in meta.get("innerInstructions") or []:
        instructions.extend(group["instructions"])
    if not any(keys[ix["programIdIndex"]] in DEX for ix in instructions):
        return
    signers = set(static[:msg["header"]["numRequiredSignatures"]]) & watched
    for before, after in helius_webhook.snapshots(tx, signers):
        owner = after["address"]
        i = static.index(owner)
        spent = meta["preBalances"][i] - meta["postBalances"][i] - (meta["fee"] if i == 0 else 0)
        delta = {h["mint"]: -int(h["amount"]) for h in before["holdings"]}
        for h in after["holdings"]:
            mint = h["mint"]
            delta[mint] = delta.get(mint, 0) + int(h["amount"])
        # Ignore fee and ordinary ATA rent, and avoid interpreting a sale as a buy.
        if spent < 5_000_000 and not any(delta.get(m, 0) < 0 for m in BASE):
            continue
        if any(v < 0 for m, v in delta.items() if m not in BASE):
            continue
        for mint, amount in delta.items():
            if amount > 0 and mint not in BASE:
                yield owner, str(Pubkey.from_string(mint))


class Discovery:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending = {}
        self.recent = deque(maxlen=50)
        self.seen = {}
        self.activity = deque(maxlen=20000)
        self.status = "off"

    def receive(self, tx, watched):
        now = time.time()
        events = list(purchases(tx, watched, now))
        with self.lock:
            self.seen = {k: t for k, t in self.seen.items() if t > now - 60}
            for owner, mint in events:
                self.activity.append((tx["blockTime"], owner, helius_webhook.signature(tx), mint))
                if mint in self.seen or len(self.pending) >= 1000:
                    continue
                self.seen[mint] = now
                self.pending[mint] = tx["blockTime"]
                self.recent.appendleft(dict(address=owner, mint=mint, ts=tx["blockTime"]))
        return events

    def take(self):
        with self.lock:
            now = time.time()
            self.pending = {m: t for m, t in self.pending.items() if now - t <= 60}
            batch = list(self.pending)[:30]
            for m in batch:
                del self.pending[m]
            return batch

    def snapshot(self):
        with self.lock:
            cutoff = time.time() - 3600
            stats = {}
            for ts, owner, sig, mint in self.activity:
                if ts > cutoff:
                    signatures, tokens = stats.setdefault(owner, (set(), set()))
                    signatures.add(sig)
                    tokens.add(mint)
            activity = {a: f"{len(sigs)} tx · {len(mints)} tokenów"
                        for a, (sigs, mints) in stats.items()}
            return dict(status=self.status, recent=list(self.recent),
                        queued=len(self.pending), activity=activity)
