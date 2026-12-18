import asyncio
import sys
import os
import json
import logging
import statistics
import math
import csv
from collections import deque
import pandas as pd
import numpy as np
import re  
from aiohttp import web        
import aiohttp_cors 
import io  # Added for safe text wrapping

# ==============================================================================
# 1. CRITICAL: Stable Event Loop Policy for Windows Executables
# ==============================================================================
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# ==============================================================================
# 2. FRESH BOOT FILE INITIALIZATION (Pops up files cleanly next to your .exe)
# ==============================================================================
# Wipes old files entirely on a brand new boot so your folder stays pristine
for log_file in ["bot_log.txt", "bot_error.txt"]:
    if os.path.exists(log_file):
        try: os.remove(log_file)
        except Exception: pass

# Pre-create fresh, empty files side-by-side with the running executable
with open("bot_log.txt", "w", encoding="utf-8") as f: f.write("")
with open("bot_error.txt", "w", encoding="utf-8") as f: f.write("")

# ==============================================================================
# 3. BUNDLE-SAFE PATHS & CONDITIONAL TERMINAL SWITCH
# ==============================================================================
# Detects a packaged build either way: PyInstaller sets sys.frozen; Nuitka
# instead drops a "__compiled__" name into this module's own globals. Checked
# together so switching build tools later can't silently slip back into
# "dev mode" inside the shipped .exe (see base_path / stdout notes below).
is_pyinstaller = getattr(sys, 'frozen', False)
is_exe = is_pyinstaller or '__compiled__' in globals()

if is_pyinstaller:
    # PyInstaller only: pocketoptionapi_async is shipped as loose files
    # extracted to a temp folder at sys._MEIPASS, so it has to be added to
    # sys.path by hand before "import pocketoptionapi_async" will work.
    base_path = os.path.join(sys._MEIPASS, "pocketoptionapi_async")
elif not is_exe:
    base_path = os.path.join(os.getcwd(), "pocketoptionapi_async")
else:
    # Nuitka: pocketoptionapi_async is compiled straight into this binary
    # (via --include-package), not shipped as loose files — nothing to point
    # sys.path at, and nothing to do here.
    base_path = None

if is_exe:
    # EXE MODE: Safely sink raw/unhandled terminal text into a UTF-8 compliant void
    # This prevents the background 'charmap' codec crash entirely when libraries bypass logging.
    sys.stdout = open(os.devnull, 'w', encoding='utf-8', errors='replace')
    sys.stderr = open(os.devnull, 'w', encoding='utf-8', errors='replace')

# TERMINAL MODE (dev, not packaged): standard stdout/stderr are left alone so you see direct data.

if base_path and base_path not in sys.path:
    sys.path.append(base_path)

from pocketoptionapi_async import AsyncPocketOptionClient, OrderDirection
from pocketoptionapi_async.constants import ASSETS

# ==============================================================================
# 4. IMMACULATE TABULAR LOGGING MATRIX (Dynamic Dev vs. Production)
# ==============================================================================
log_formatter = logging.Formatter('%(asctime)s.%(msecs)03d | %(levelname)-8s | %(message)s', datefmt='%Y-%m-%d %H:%M:%S')

root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)

# Wipe out any default chaotic logs that PyInstaller tries to attach
while root_logger.handlers:
    root_logger.removeHandler(root_logger.handlers)

# bot_error.txt ALWAYS gets every WARNING and above, from anywhere in the
# code, in both modes — unchanged from before, and not restricted to the
# 9 plain lines below (an error is still an error).
stderr_handler = logging.FileHandler("bot_error.txt", encoding="utf-8", delay=False)
stderr_handler.setFormatter(log_formatter)
stderr_handler.setLevel(logging.WARNING)
root_logger.addHandler(stderr_handler)

if not is_exe:
    # --- LIVE DEVELOPMENT TERMINAL MODE ---
    # Full detail still streams to the console for development/testing —
    # this is NOT what ends up in bot_log.txt any more (see below).
    safe_stdout = io.TextIOWrapper(sys.__stdout__.buffer, encoding='utf-8', errors='replace')
    console_handler = logging.StreamHandler(safe_stdout)
    console_handler.setFormatter(log_formatter)
    console_handler.setLevel(logging.INFO)
    root_logger.addHandler(console_handler)

# ------------------------------------------------------------------------
# bot_log.txt: a SEPARATE, narrow logger — not the root logger. Only the
# handful of plain status lines below are ever written here (connection
# up/down, active/paused, trade outcome, stop reasons). It does not use
# propagate=True, so the hundreds of other logging.info(...)/warning(...)
# calls throughout this file never land in this file, only in the console
# (dev mode) and, for warnings/errors, in bot_error.txt.
# ------------------------------------------------------------------------
status_formatter = logging.Formatter('%(asctime)s | %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
status_log = logging.getLogger("bot_status")
status_log.setLevel(logging.INFO)
status_log.propagate = False
status_file_handler = logging.FileHandler("bot_log.txt", encoding="utf-8", delay=False)
status_file_handler.setFormatter(status_formatter)
status_log.addHandler(status_file_handler)
if not is_exe:
    status_console_handler = logging.StreamHandler(safe_stdout)
    status_console_handler.setFormatter(status_formatter)
    status_log.addHandler(status_console_handler)

# C. MUTE BACKGROUND NETWORK SPAM
logging.getLogger("aiohttp").setLevel(logging.CRITICAL)
logging.getLogger("asyncio").setLevel(logging.CRITICAL)
logging.getLogger("urllib3").setLevel(logging.CRITICAL)

# Suppress pocketoptionapi_async library internals from log files.
# The library logs every websocket message, send, receive, and process
# step at DEBUG/INFO level — useful for deep debugging but pure noise
# for normal operation. WARNING and above still comes through so genuine
# library errors are never hidden.
logging.getLogger("pocketoptionapi_async").setLevel(logging.WARNING)
logging.getLogger("pocketoptionapi_async.websocket_client").setLevel(logging.WARNING)
logging.getLogger("pocketoptionapi_async.client").setLevel(logging.WARNING)
logging.getLogger("pocketoptionapi_async.connection_keep_alive").setLevel(logging.WARNING)

logging.info("🚀 EXECUTIVE EXECUTABLE ENGINE ONLINE & IMMACULATELY FORMATTED.")

# --- 4. REPAIRED INITIAL STATE (Live Standby) ---
state = {
    "client": None, 
    "is_running": True,           # FIXED: Set to True so UI shows READY instead of BOT STOPPED
    "is_paused": False,
    "manual_pause": False,        # Set by UI PAUSE button — never overridden by auto logic
    "ever_connected": False,      # True once this SYNC session has connected at least once —
                                   # lets the content script tell "never synced yet" apart from
                                   # "was connected, just lost it" (a real network drop), since
                                   # is_connected alone looks identical in both cases.
    "multipliers": [1.0] * 10,    # Updated to 10 slots to match UI boxes
    "base_amount": 1.0, 
    "current_stake": 1.0, 
    "current_step": 0, 
    "order_error": None,           # last order refusal reported by PocketOption (see on_order_refusal)
    "refusals_in_row": 0,
    "duration": 5,                 # Trade expiry in seconds, from the EXP (S) box. Independent of
                                    # chart_tf (the bar size); defaults to chart_tf if the box is empty
    "chart_tf": 5,                 # The ONE active timeframe, set from the UI — any
                                    # positive number of seconds is accepted, no
                                    # restriction to a fixed list. Only this one is watched;
                                    # switching it is the same idea as switching asset.
    "is_trading": False,
    "daily_profit": 0.0, 
    "daily_goal": 50.0,
    "funds_to_risk": 400.0, 
    "last_bar_time": 0, 
    "ssid": "", 
    "alerts": [], 
    "payout": 0,                  # Block trading until WebSocket delivers real payout data
    "min_payout": 90,
    "content_payout": None,       # Content script's own scraped-vs-websocket decision
    "content_payout_time": 0,     # When content_payout was last reported, for freshness checks
    "live_low_payout_since": 0,   # Live-only engine-side auto-switch: 0 = fine, timestamp = been
                                   # continuously paused for low payout since then (no DOM involved)
    "live_last_auto_switch_attempt": 0,  # Throttle for the live auto-switch scan below
    "active_asset": "EURUSD_otc",
    "last_trade": {"asset": "EURUSD_otc", "status": "WAITING"},
    
    # =========================================================================
    # REAL-TIME INFRASTRUCTURE STORAGE INJECTIONS
    # =========================================================================
    "bar_tracker": {},            # Per-asset bar aggregation for the ONE active
                                   # timeframe (chart_tf) — see on_live_tick()
    "last_processed_bar": {},     # Per asset — the start-time of the last bar
                                   # this engine already evaluated, so a closed
                                   # bar is only ever checked once, not
                                   # re-checked on every loop tick
    "recent_trades": deque(maxlen=20),  # Signatures of the last trades placed — used to tell
                                         # an in-flight trade apart from identical earlier ones
                                         # when its result is looked up on the page
    "pending_trade": None,        # The one trade currently awaiting a result (mirrors pending_trade.json)
    "reconcile_request": None,    # Handed to the content script via STATUS: "find this trade's result"
    "reconcile_result": None,     # Filled in by the content script's RECONCILE_RESULT action
    "connect_lock": None,         # Shared by SYNC and the reconnect monitor (created lazily)
    "reconciling": False,         # True while a restart-recovery lookup is in progress
    "recover_snapshot": None,     # Step/profit/streak restored from pending_trade.json
    "last_clock_skip_log": 0,     # Track timestamp signatures for clock protection
    "consecutive_losses": 0,      # Live count of consecutive confirmed losses (reset on win)
    "last_trade_time": 0,         # Shared cooldown timer — set by both the automated
                                   # loop and the manual TRADE action so the two can't
                                   # fire overlapping trades within the same window
    # =========================================================================
}

# The only valid values chart_tf can be set to — matches the spec's list of
# timeframes this bot needs to support: 5s, 10s, 15s, 30s, 1min.
# The only valid values chart_tf can be set to — matches the FULL spec list:
# S5, S10, S15, S30, M1, M2, M3 (in seconds: 5, 10, 15, 30, 60, 120, 180).
# Previously only had 5 of these 7 — M2 and M3 were silently unsupported.
# No fixed list of "valid" timeframes — PocketOption's actual range (and
# any future changes to it) shouldn't need to be hand-maintained here.
# Any positive whole number of seconds is accepted; the only real check is
# that it's a sane positive number, not a specific enumerated set.
def is_valid_timeframe(tf):
    return isinstance(tf, int) and tf > 0



# --- 5. MASTER UNIVERSAL ASSET CLEANER ---
def format_asset(raw_asset):
    raw_str = str(raw_asset).upper().strip()
    is_otc = "OTC" in raw_str
    
    # Strip non-alphanumeric (removes /, spaces, brackets etc.)
    clean_key = re.sub(r'[^A-Z0-9]', '', raw_str.replace("OTC", ""))

    # THE DYNAMIC REGISTRY (Corrected for PO 2026)
    REGISTRY = {
        "KES": "KESUSD_otc",
        "KESUSD": "KESUSD_otc", 
        "NGN": "NGNUSD_otc",
        "NGNUSD": "NGNUSD_otc",
        "ZAR": "ZARUSD_otc",
        "ZARUSD": "ZARUSD_otc",
        "UAH": "UAHUSD_otc",
        "UAHUSD": "UAHUSD_otc",
        "CNY": "USDCNY_otc",
        "TRY": "USDTRY_otc",
        "RUB": "USDRUB_otc",
        "HUF": "EURHUF_otc",
        "NOK": "CHFNOK_otc",
        "GOLD": "XAUUSD_otc" if is_otc else "XAUUSD",
        "SILVER": "XAGUSD",
        "BTC": "BTCUSD",
        "BTCUSD": "BTCUSD_otc" if is_otc else "BTCUSD",
        "BITCOIN": "BTCUSD_otc",
        "US100": "US100_otc" if is_otc else "US100",
        "SP500": "SP500_otc" if is_otc else "SP500"
    }

    # 1. Check for specific registry match (Prevents AEDCNY -> USDCNY hijack)
    if clean_key in REGISTRY:
        return REGISTRY[clean_key]

    # 2. Fallback to standard PO suffix format
    if is_otc:
        return f"{clean_key}_otc"
    
    return clean_key

import time 

def detect_demo_from_ssid(raw_ssid: str) -> bool:
    """
    Reads the actual isDemo value out of the pasted SSID string itself —
    the same value the login handshake in client.py already honors —
    instead of engine.py using a fixed, disconnected value of its own.

    This is what closes the gap between "what account we're logged into"
    (decided by the pasted SSID) and "what mode we tell the client to use
    for trading" (previously always hardcoded True here, regardless of
    what was actually pasted).

    Defaults to True (demo) if the field can't be found at all, since
    that's the safer failure mode.
    """
    try:
        match = re.search(r'"isDemo"\s*:\s*(true|false|1|0)', str(raw_ssid), re.IGNORECASE)
        if match:
            val = match.group(1).lower()
            return val in ("1", "true")
    except Exception:
        pass
    return True  # Safe default when the field is missing/unparseable


# ==============================================================================
# 3-DAY TRIAL
# ------------------------------------------------------------------------------
# Measured on PocketOption's OWN server clock, taken straight from live tick
# data — never the PC's clock. Turning the computer's clock back changes
# nothing here, because the PC's clock is never read or trusted at all.
#
# The first server time ever seen is written ONCE to TWO places: the obvious
# trial.dat next to the exe, and a second, inconspicuous "shadow" copy tucked
# into a normal per-user system folder far away from the exe. Every run after
# that, the engine only ever READS both files and requires them to still
# agree — nothing here "counts seconds" while the bot is closed; it simply
# re-checks the gap between two numbers each time it runs.
#
# This is what makes deleting trial.dat alone no longer a free reset: the
# shadow copy survives in a location nobody deleting "the trial file next to
# the exe" would think to look for, so the two no longer match, and a
# mismatch (or either copy being tampered with) is treated as an already-
# expired trial, not a clean slate.
# ==============================================================================
def _app_base_dir():
    """Absolute folder this program is actually running from — deliberately
    NOT the shell's current working directory. "trial.dat" used to be a bare
    relative path, which resolves against whatever cwd happens to be active
    when the exe/script is launched — different every time someone runs it
    from a different Terminal session, a different folder, or a reinstalled
    copy. The hidden shadow copy (_trial_shadow_path()) always lives at one
    fixed, absolute location regardless of cwd, so the moment trial.dat's
    cwd-relative location drifts, the two stop matching and get treated as
    tampered — even though nothing was actually tampered with. Anchoring
    both to one real, stable, absolute path fixes that."""
    try:
        if getattr(sys, 'frozen', False) or '__compiled__' in globals():
            # Running as the compiled exe/app (Nuitka sets __compiled__,
            # PyInstaller-style builds set sys.frozen) — use the actual
            # binary's own folder, not sys.argv[0]'s cwd-relative form.
            return os.path.dirname(os.path.abspath(sys.argv[0]))
        return os.path.dirname(os.path.abspath(__file__))
    except Exception as e:
        logging.debug(f"_app_base_dir() failed, falling back to cwd: {e}")
        return os.getcwd()


TRIAL_HOURS = 72
TRIAL_PATH = os.path.join(_app_base_dir(), "trial.dat")
TRIAL_SECRET = "zz-sniper-trial-2026"  # baked into this file, which PyArmor obfuscates before shipping

# --- PASSWORD-BASED TRIAL EXTENSION (added 2026-12-18) ---
# For Joe's build specifically: instead of needing an owner.key file placed
# physically next to his exe (impossible to do remotely on someone else's
# machine), he can click "EXTEND TRIAL" on the panel and type a password.
# Each correct entry adds EXTENSION_HOURS to the trial's total allowed
# window. Same caveat as every other hardcoded secret in this file: it sits
# in plain text inside the compiled binary and is recoverable with a
# `strings` scan — acceptable here only because this build goes to one
# known, trusted person, not to the general buyer population (that build is
# engine_buyer_trial.py, which has no such mechanism at all).
EXTENSION_HOURS = 24
EXTENSION_PASSWORD = "effective10"  # compared case-insensitively — see the EXTEND_TRIAL handler below


def _trial_sig_v2(ts_str: str, ext_count: int) -> str:
    import hashlib
    return hashlib.sha256(f"{TRIAL_SECRET}:{ts_str}:{ext_count}".encode("utf-8")).hexdigest()


def _trial_sig(ts_str: str) -> str:
    """Original (v1) signature format — kept only so a trial.dat/shadow file
    written before this extension feature existed still verifies correctly
    instead of being treated as tampered. New files are never written in
    this format; see _trial_sig_v2 above."""
    import hashlib
    return hashlib.sha256(f"{TRIAL_SECRET}:{ts_str}".encode("utf-8")).hexdigest()


def _trial_shadow_path():
    """Where the second, hidden copy of the trial record lives — a normal-
    looking per-user system folder, nowhere near the exe or trial.dat, so
    finding and deleting one doesn't mean finding the other."""
    try:
        if sys.platform == 'win32':
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            d = os.path.join(base, "Microsoft", "WindowsCache")
        elif sys.platform == 'darwin':
            d = os.path.join(os.path.expanduser("~"), "Library", "Caches", ".sysmeta")
        else:
            d = os.path.join(os.path.expanduser("~"), ".cache", ".sysmeta")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "runtime.dat")
    except Exception as e:
        logging.debug(f"_trial_shadow_path failed: {e}")
        return None  # if this ever fails, trial.dat alone still protects as before


def _read_trial_file(path):
    """Returns (server_time, extension_count) from ONE trial file if valid,
    'TAMPERED' if the file exists but its signature doesn't match (corrupt,
    hand-edited, or rolled back), or None if the file doesn't exist at all.
    Understands both the original 2-field format (ts|sig, extension_count
    implicitly 0) written before the extension feature existed, and the
    current 3-field format (ts|ext_count|sig) written from now on — so a
    file from an older build still verifies instead of reading as tampered."""
    try:
        if path and os.path.exists(path):
            raw = open(path, "r", encoding="utf-8").read().strip()
            parts = raw.split("|")
            if len(parts) == 3:
                ts_str, ext_str, sig = parts
                if sig == _trial_sig_v2(ts_str, int(ext_str)):
                    return (float(ts_str), int(ext_str))
                return "TAMPERED"
            elif len(parts) == 2:
                ts_str, sig = parts
                if sig == _trial_sig(ts_str):
                    return (float(ts_str), 0)
                return "TAMPERED"
            return "TAMPERED"
    except Exception as e:
        logging.debug(f"_read_trial_file({path}) failed: {e}")
        return "TAMPERED"  # an unreadable/corrupt file is treated the same as tampering, not a free reset
    return None


def _write_trial_file(path, server_time: float, ext_count: int = 0):
    try:
        if not path:
            return
        ts_str = repr(float(server_time))
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"{ts_str}|{ext_count}|{_trial_sig_v2(ts_str, ext_count)}")
    except Exception as e:
        logging.debug(f"_write_trial_file({path}) failed: {e}")


def _load_trial_start():
    """Reads BOTH the visible trial.dat and the hidden shadow copy and
    requires them to still agree (same server-time AND same extension
    count). Either one missing or mismatched — after the trial has already
    started once — is treated as tampering, not a free reset: resetting the
    trial now means finding and deleting both copies (one of which is
    deliberately not where anyone would expect it).

    Returns (server_time, extension_count), 'TAMPERED', or None (never
    started)."""
    shadow_path = _trial_shadow_path()
    primary = _read_trial_file(TRIAL_PATH)
    shadow = _read_trial_file(shadow_path)

    if primary == "TAMPERED" or shadow == "TAMPERED":
        return "TAMPERED"

    if primary is None and shadow is None:
        return None  # genuinely first run ever — neither copy exists

    if primary is None or shadow is None:
        # One copy is missing but the other survived — someone (or something)
        # deleted just one of the two. Exactly the case this guards against.
        return "TAMPERED"

    primary_ts, primary_ext = primary
    shadow_ts, shadow_ext = shadow
    if abs(primary_ts - shadow_ts) > 5:  # tiny slack for float round-tripping only
        return "TAMPERED"
    if primary_ext != shadow_ext:
        return "TAMPERED"

    return (primary_ts, primary_ext)


def _save_trial_start(server_time: float, ext_count: int = 0):
    _write_trial_file(TRIAL_PATH, server_time, ext_count)
    _write_trial_file(_trial_shadow_path(), server_time, ext_count)


def grant_trial_extension() -> bool:
    """Called from the EXTEND_TRIAL action once the submitted password has
    already been checked against EXTENSION_PASSWORD. Adds one more
    EXTENSION_HOURS block on top of whatever's already recorded. Returns
    False (does nothing) if the trial record is missing (nothing to extend
    yet — the trial only starts on the very first live tick) or already
    flagged as tampered (an extension can't resurrect a tampered record;
    that lock stays permanent, exactly as before)."""
    current = _load_trial_start()
    if current in (None, "TAMPERED"):
        return False
    ts, ext_count = current
    _save_trial_start(ts, ext_count + 1)
    return True


OWNER_BYPASS_PATH = "owner.key"
OWNER_BYPASS_SECRET = "zz-sniper-owner-dan-2026"  # never ship a file containing this to a customer


def _owner_bypass_active() -> bool:
    """Lets the actual developer skip the trial lock entirely on their own
    machine, without weakening it for anyone else. It only works if a local
    file named owner.key exists next to the exe AND its contents match
    OWNER_BYPASS_SECRET exactly — an empty or wrong file does nothing, so a
    stray file left behind by accident can't silently bypass the lock.
    Simply never include owner.key in anything built or handed to a
    customer and the 72-hour trial applies to them exactly as before."""
    try:
        if os.path.exists(OWNER_BYPASS_PATH):
            content = open(OWNER_BYPASS_PATH, "r", encoding="utf-8").read().strip()
            return content == OWNER_BYPASS_SECRET
    except Exception as e:
        logging.debug(f"_owner_bypass_active failed: {e}")
    return False


def check_trial_expired(server_time: float) -> bool:
    """Call with PocketOption's current server time (from a live tick), not
    the PC clock. First call ever: records that moment as the trial start and
    returns False. Every call after that: returns True once more than
    TRIAL_HOURS (plus any password-granted EXTENSION_HOURS blocks — see
    grant_trial_extension()) have passed on PocketOption's own clock since
    that start. Skipped entirely if _owner_bypass_active() — see above."""
    if _owner_bypass_active():
        return False
    start = _load_trial_start()
    if start == "TAMPERED":
        return True
    if start is None:
        _save_trial_start(server_time)
        return False
    ts, ext_count = start
    allowed_hours = TRIAL_HOURS + (ext_count * EXTENSION_HOURS)
    return (server_time - ts) > (allowed_hours * 3600)


# ==============================================================================
# PENDING-TRADE RECOVERY
# ------------------------------------------------------------------------------
# If the bot loses track of a trade's result (laptop blackout, sleep, crash,
# long disconnect), the broker has still settled it and PocketOption's own
# "Closed" trades list shows the outcome. The engine records every placed trade
# in pending_trade.json, and when a result goes missing it asks the content
# script to read that trade's result off the page, then applies it exactly as a
# live result would be applied. If the page can't give a clear answer, the old
# behaviour is kept: the bot stays on the same step and never guesses.
# ==============================================================================
PENDING_TRADE_PATH = "pending_trade.json"
PENDING_MAX_AGE_SEC = 3 * 3600   # A leftover trade older than this is discarded, not recovered
RECONCILE_WAIT_SEC = 180         # Total time to keep asking the page (a blackout can outlast one quick try:
                                 # the page itself may still be offline or catching up)
RECONCILE_TRY_SEC = 10           # Time allowed for the page to answer each individual ask
RECONCILE_RETRY_GAP_SEC = 5      # Pause between asks


def save_pending_trade(info: dict):
    try:
        tmp = PENDING_TRADE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(info, f)
        os.replace(tmp, PENDING_TRADE_PATH)
    except Exception as e:
        logging.debug(f"save_pending_trade failed: {e}")


def load_pending_trade():
    try:
        if os.path.exists(PENDING_TRADE_PATH):
            with open(PENDING_TRADE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        logging.debug(f"load_pending_trade failed: {e}")
    return None


def clear_pending_trade(trade_id=None):
    """Remove the pending-trade record. With a trade_id, only if it's that trade's."""
    try:
        if trade_id is not None:
            cur = load_pending_trade()
            if cur and str(cur.get("trade_id")) != str(trade_id):
                return
        if os.path.exists(PENDING_TRADE_PATH):
            os.remove(PENDING_TRADE_PATH)
    except Exception as e:
        logging.debug(f"clear_pending_trade failed: {e}")
    cur_mem = state.get("pending_trade")
    if cur_mem and (trade_id is None or str(cur_mem.get("trade_id")) == str(trade_id)):
        state["pending_trade"] = None


async def request_page_result(pend, wait=RECONCILE_WAIT_SEC):
    """Ask the content script to read this trade's result off the page's
    Closed-trades list. Returns its answer dict, or None if it never answers
    (page closed, extension not polling, etc)."""
    # The trade has to have actually settled before the page can show it.
    settle_at = float(pend.get("placed_at", 0)) + float(pend.get("duration", 5)) + 3
    delay = settle_at - time.time()
    if delay > 0:
        await asyncio.sleep(min(delay, 60))

    logging.info(
        f"🔍 CHECKING PAGE for result of trade {pend.get('trade_id')}: "
        f"{str(pend.get('direction')).upper()} {pend.get('asset')} ${float(pend.get('stake', 0)):.2f}"
    )
    res = None
    overall_deadline = time.time() + wait
    attempt = 0
    while time.time() < overall_deadline:
        attempt += 1
        req_id = f"{int(time.time() * 1000) % 10**8}-{attempt}"
        state["reconcile_result"] = None
        state["reconcile_request"] = {
            "request_id": req_id,
            "asset": pend.get("asset"),
            "direction": pend.get("direction"),
            "stake": float(pend.get("stake", 0)),
            "placed_at": float(pend.get("placed_at", 0)),
            "duration": int(pend.get("duration", 5)),
            "known_before": int(pend.get("known_before", 0)),
        }
        res = None
        try:
            try_deadline = min(time.time() + RECONCILE_TRY_SEC, overall_deadline)
            while time.time() < try_deadline:
                r = state.get("reconcile_result")
                if r and r.get("request_id") == req_id:
                    res = r
                    break
                await asyncio.sleep(0.5)
        finally:
            cur_req = state.get("reconcile_request")
            if cur_req and cur_req.get("request_id") == req_id:
                state["reconcile_request"] = None

        if res and res.get("outcome") in ("WIN", "LOSS", "DRAW"):
            return res
        # No answer / not on the page yet (e.g. the page is still offline or
        # catching up after the same outage) — wait a moment and ask again.
        if time.time() + RECONCILE_RETRY_GAP_SEC < overall_deadline:
            await asyncio.sleep(RECONCILE_RETRY_GAP_SEC)
        else:
            break

    if res is None:
        logging.warning("🔍 PAGE CHECK: no answer from the page (is the PocketOption tab open with the extension running?)")
    else:
        logging.warning(f"🔍 PAGE CHECK: no clear match for that trade after {attempt} tries ({res.get('outcome')}, {res.get('matches')} candidate rows)")
    return res


def apply_recovered_result(pend, res, source="page"):
    """Apply a result that was recovered after the fact, with the same effect a
    live result has on step, streak, profit and the next-step balance check."""
    trade_id = pend.get("trade_id")
    done = state.setdefault("applied_trade_ids", set())
    if trade_id in done:
        return
    done.add(trade_id)

    stake = float(pend.get("stake", 0))
    meta = dict(pend.get("meta") or {})
    asset_name = pend.get("asset", "")
    outcome = res.get("outcome")
    tag = f"(recovered from {source})"

    def _stat(key):
        if asset_name:
            st = state.setdefault("asset_stats", {}).setdefault(asset_name, {"wins": 0, "losses": 0, "draws": 0})
            st[key] = st.get(key, 0) + 1

    if outcome == "DRAW":
        logging.info(f"🔄 CONTRACT RESOLVED [DRAW] | ID: {trade_id} {tag}")
        status_log.info("Trade draw")
        _stat("draws")
        state["daily_profit"] += stake  # stake was deducted at placement; a draw returns it
        log_trade_csv({**meta, "timestamp": time.time(), "stake": stake,
                       "trade_id": trade_id, "outcome": "DRAW", "net_profit": 0})
    elif outcome == "WIN":
        returned = float(res.get("returned") or 0)
        if returned <= stake:
            returned = stake + float(res.get("net") or 0)
        net = returned - stake
        state["last_raw_payout"] = returned
        state["daily_profit"] += returned
        logging.info(f"💰 CONTRACT RESOLVED [WIN] | ID: {trade_id} | Net: +${net:.2f} {tag}")
        status_log.info("Trade won")
        _stat("wins")
        log_trade_csv({**meta, "timestamp": time.time(), "stake": stake,
                       "trade_id": trade_id, "outcome": "WIN", "net_profit": net})
        state["current_step"] = 0
        state["consecutive_losses"] = 0
    else:  # LOSS
        state["current_step"] += 1
        state["consecutive_losses"] = state.get("consecutive_losses", 0) + 1
        logging.info(
            f"📉 CONTRACT RESOLVED [LOSS] | ID: {trade_id} | Net: -${stake:.2f} | "
            f"Now on Step {state['current_step']} | Streak: {state['consecutive_losses']} {tag}"
        )
        status_log.info("Trade lost")
        _stat("losses")
        log_trade_csv({**meta, "timestamp": time.time(), "stake": stake,
                       "trade_id": trade_id, "outcome": "LOSS", "net_profit": -stake})

        # Same next-step checks as a live loss.
        virtual_balance = state.get("funds_to_risk", 0) + state.get("daily_profit", 0)
        current_step = state["current_step"]
        if current_step >= len(state["multipliers"]):
            alert_msg = f"🛑 MAX LEVELS REACHED: Lost on Step {current_step}. Bot stopped. Balance remaining: ${virtual_balance:.2f}"
            state["alerts"].append(alert_msg)
            state["is_running"] = False
            logging.warning(alert_msg)
            status_log.info("Stopped: ran out of funds for next stake")
        else:
            next_stake = round(float(state["base_amount"]), 2)
            for i in range(current_step):
                try:
                    mult = float(state["multipliers"][i]) if i < len(state["multipliers"]) else 1.0
                    if mult <= 0: break
                    next_stake = round(next_stake * mult, 2)
                except Exception:
                    pass
            if next_stake > virtual_balance:
                alert_msg = (
                    f"🚨 INSUFFICIENT BALANCE: "
                    f"Lost on Step {current_step} (Stake was ${stake:.2f}). "
                    f"Next Step {current_step + 1} requires ${next_stake:.2f} "
                    f"but only ${virtual_balance:.2f} remaining. Bot stopped."
                )
                state["alerts"].append(alert_msg)
                state["is_running"] = False
                logging.warning(alert_msg)
                status_log.info("Stopped: ran out of funds for next stake")


async def run_startup_recovery(pend):
    """After a restart: the previous run died with a trade in flight. The ladder
    position was already restored in the SYNC handler; here we look the trade's
    result up on the page and apply it. The strategy loop is held (is_trading)
    until this finishes so nothing fires on a half-recovered state."""
    try:
        for _ in range(60):  # wait up to 30s for the session to come up
            c = state.get("client")
            if c and getattr(c, "is_connected", False):
                break
            await asyncio.sleep(0.5)
        logging.warning(
            f"♻️ RECOVERY: previous run ended with trade {pend.get('trade_id')} unresolved "
            f"({str(pend.get('direction')).upper()} {pend.get('asset')} ${float(pend.get('stake', 0)):.2f}, "
            f"Level {int(pend.get('step', 0)) + 1}). Looking for its result on the page..."
        )
        res = await request_page_result(pend)
        if res and res.get("outcome") in ("WIN", "LOSS", "DRAW"):
            apply_recovered_result(pend, res, source="page")
        else:
            # SECOND CHOICE: the page couldn't confirm it (tab not open, extension
            # not running, trade already scrolled out of the recent list). Rather
            # than silently guessing OR blindly repeating the pre-trade step —
            # which would wrongly keep a higher martingale stake alive forever if
            # this trade had actually won — compare the account balance from
            # right before this trade was placed to the balance right now. Same
            # technique the live watchdog already uses when its own page lookup
            # fails; this just makes it available after a restart too, since
            # pre_trade_balance is now saved into pending_trade.json itself.
            pre_balance = pend.get("pre_trade_balance")
            stake = float(pend.get("stake", 0))
            if pre_balance is None:
                logging.warning(
                    f"♻️ RECOVERY: result could not be confirmed, and no pre-trade "
                    f"balance was saved for this trade either. Staying on Step "
                    f"{state.get('current_step', 0)} (nothing left to guess from)."
                )
            else:
                try:
                    c = state.get("client")
                    account_data = await asyncio.wait_for(c.get_balance(), timeout=5.0)
                    if hasattr(account_data, 'balance'):
                        remote_balance = float(account_data.balance)
                    elif isinstance(account_data, dict):
                        remote_balance = float(account_data.get("balance", 0) or account_data.get("data", {}).get("balance", 0))
                    else:
                        remote_balance = float(account_data)

                    pre_balance = float(pre_balance)
                    if abs(remote_balance - pre_balance) < 0.01:
                        balance_res = {"outcome": "DRAW"}
                    elif remote_balance > pre_balance:
                        balance_res = {"outcome": "WIN", "net": remote_balance - pre_balance}
                    else:
                        balance_res = {"outcome": "LOSS"}
                    logging.warning(
                        f"♻️ RECOVERY: page couldn't confirm it, so using the balance "
                        f"change since this trade was placed instead -> {balance_res['outcome']}"
                    )
                    apply_recovered_result(pend, balance_res, source="balance")
                except Exception as bal_err:
                    logging.error(
                        f"❌ RECOVERY: balance-delta fallback also failed ({bal_err}). "
                        f"Staying on Step {state.get('current_step', 0)} (nothing left to guess from)."
                    )
        clear_pending_trade(pend.get("trade_id"))
    except Exception as e:
        logging.error(f"❌ Startup recovery error: {e}")
    finally:
        state["reconciling"] = False
        state["recover_snapshot"] = None
        state["is_trading"] = False


# ==============================================================================
# CONNECTION MANAGEMENT
# ------------------------------------------------------------------------------
# Why this exists: the PocketOption library starts a new background "reconnection
# monitor" and ping task every time it (re)connects, and never cancels the old
# ones. After a few drops or SYNCs there are several monitors alive. When the
# connection dies they ALL wake up and reconnect at once on the same socket
# ("cannot call recv while another coroutine is already waiting"), knock each
# other off, and the bot never recovers until the process is killed. SYNC made it
# worse: it only cancelled the newest monitor of the old client, so the rest kept
# reconnecting the abandoned client with the same session.
#
# So: every client is created with the library's own auto-reconnect OFF, and this
# engine is the ONLY thing that reconnects — one at a time, behind a lock, always
# on a brand-new client object, with the old one fully torn down first. This is
# exactly what killing and restarting the bot did by hand, minus the restart.
# ==============================================================================
CONNECTION_CHECK_SEC = 20          # How often the monitor looks at the connection
TEARDOWN_TIMEOUT_SEC = 10          # Max time to wait for an old client to disconnect
CONNECT_TIMEOUT_SEC = 45           # Max time for one connection attempt
CONNECT_ATTEMPTS = 3               # Fresh-client attempts per rebuild / SYNC


def get_connect_lock():
    """One lock shared by the monitor and SYNC, so only one connection is ever
    being built or torn down at a time. Created lazily so it binds to the
    running event loop."""
    lock = state.get("connect_lock")
    if lock is None:
        lock = asyncio.Lock()
        state["connect_lock"] = lock
    return lock


async def on_order_refusal(data):
    """PocketOption answers a refused order with  failopenOrder  followed by
    {'error': 'IncorrectExpTime', 'amount': 2, 'asset': 'AUDCAD'}. The library
    ignores that message and, after 30 s, pretends the order is active. Record
    it so place_new_order can react at once."""
    try:
        if (isinstance(data, dict) and "error" in data and "asset" in data
                and "amount" in data and "requestId" not in data):
            state["order_error"] = {"time": time.time(), "error": str(data.get("error")),
                                    "asset": str(data.get("asset")), "amount": data.get("amount")}
    except Exception as e:
        logging.debug(f"on_order_refusal failed: {e}")


def make_client():
    """A fresh client with the library's own reconnect machinery switched off —
    this engine handles reconnection itself (see above)."""
    client = AsyncPocketOptionClient(
        state["ssid"], is_demo=state.get("is_demo", True), auto_reconnect=False
    )
    try:
        client._websocket.add_event_handler("json_data", on_order_refusal)
    except Exception as e:
        logging.warning(f"Could not hook order-refusal messages: {e}")
    return client


def cancel_client_tasks(client):
    """Cancel every background task still running on behalf of this client
    (the library only ever cancels the newest one). Returns how many."""
    cancelled = 0
    try:
        for t in asyncio.all_tasks():
            coro = t.get_coro()
            frame = getattr(coro, "cr_frame", None)
            if (frame is not None
                    and frame.f_locals.get("self") is client
                    and getattr(coro, "__name__", "") in ("_reconnection_monitor", "_ping_loop")):
                t.cancel()
                cancelled += 1
    except Exception as e:
        logging.debug(f"cancel_client_tasks failed: {e}")
    return cancelled


async def teardown_client(client):
    """Fully shut an old client down. Never raises, never hangs."""
    if client is None:
        return
    try:
        n = cancel_client_tasks(client)
        if n:
            logging.info(f"🧹 Cancelled {n} leftover background task(s) from the old connection.")
    except Exception:
        pass
    try:
        await asyncio.wait_for(client.disconnect(), timeout=TEARDOWN_TIMEOUT_SEC)
    except Exception as e:
        logging.debug(f"old client disconnect: {e}")
    try:
        cancel_client_tasks(client)   # catch anything disconnect() itself started
    except Exception:
        pass


async def connect_fresh_client():
    """Try up to CONNECT_ATTEMPTS fresh clients. Returns a connected client, or
    None. Caller must hold the connect lock."""
    for attempt in range(1, CONNECT_ATTEMPTS + 1):
        client = make_client()
        try:
            await asyncio.wait_for(client.connect(), timeout=CONNECT_TIMEOUT_SEC)
        except Exception as e:
            logging.warning(f"⚠️ Connection attempt {attempt}/{CONNECT_ATTEMPTS} failed: {e}")
        if getattr(client, "is_connected", False):
            return client
        await teardown_client(client)
        if attempt < CONNECT_ATTEMPTS:
            await asyncio.sleep(2 * attempt)
    return None


async def resubscribe_active_asset(client):
    active_asset = state.get("active_asset")
    chart_tf = state.get("chart_tf", 5)
    if not (active_asset and state.get("is_running")):
        return
    # The server needs a moment after authentication before it will honour a
    # changeSymbol subscription; sending it immediately gets silently ignored.
    await asyncio.sleep(3.0)
    for attempt in range(1, 3):
        try:
            await client.subscribe_symbol_stream(active_asset, chart_tf, on_live_tick)
            logging.info(f"📡 AUTO-RESUBSCRIBED: {active_asset} ({chart_tf}s) after reconnect (attempt {attempt}).")
            break
        except Exception as sub_err:
            logging.error(f"⚠️ Auto-resubscribe attempt {attempt} failed: {sub_err}")
            if attempt < 2:
                await asyncio.sleep(2.0)

    # Shadow correlation companions (real pairs only) — same resilience
    # treatment as the primary asset above, just purely for logging. An
    # asset can have several companions now, so each gets its own retry.
    for companion_asset, _rel in get_correlation_companions(active_asset):
        for attempt in range(1, 3):
            try:
                await client.subscribe_symbol_stream(companion_asset, chart_tf, on_live_tick)
                logging.info(f"📡 SHADOW CORR AUTO-RESUBSCRIBED: {companion_asset} ({chart_tf}s) after reconnect (attempt {attempt}).")
                break
            except Exception as sub_err:
                logging.error(f"⚠️ Shadow correlation auto-resubscribe attempt {attempt} failed for {companion_asset}: {sub_err}")
                if attempt < 2:
                    await asyncio.sleep(2.0)


async def rebuild_connection():
    """Replace the current client with a fresh, connected one."""
    async with get_connect_lock():
        old = state.get("client")
        await teardown_client(old)
        new = await connect_fresh_client()
        if new is None:
            logging.error("❌ Could not re-establish the connection. Will try again shortly.")
            state["sync_failed"] = True
            return False
        state["client"] = new
        state["last_stream_time"] = time.time()
        state["sync_failed"] = False
        logging.info("✅ Reconnected successfully.")
        status_log.info("Connection successful")
    await resubscribe_active_asset(new)
    return True


async def connection_monitor():
    """Background task to ensure the API stays connected while running."""
    consecutive_dead_ticks = 0   # connected, but the data stream has gone quiet
    consecutive_down_ticks = 0   # not connected at all

    while True:
        try:
            if state.get("is_running") and state.get("ssid") and not get_connect_lock().locked():
                client = state.get("client")   # may be None if the very first SYNC never managed to connect
                is_up = bool(client and client.is_connected)

                # Stalled = connected but no data for 40s
                last_update = state.get("last_stream_time", time.time())
                stream_stalled = (time.time() - last_update) > 40
                if is_up and stream_stalled:
                    consecutive_dead_ticks += 1
                else:
                    consecutive_dead_ticks = 0

                # Down = not connected. One check of grace first, so a quick
                # socket-level blip can heal itself before we rebuild.
                if is_up:
                    consecutive_down_ticks = 0
                else:
                    consecutive_down_ticks += 1

                if consecutive_down_ticks >= 2 or consecutive_dead_ticks >= 3:
                    logging.warning("📡 Connection lost or WebSocket stalled. Attempting reconnect...")
                    status_log.info("Connection lost")
                    consecutive_down_ticks = 0
                    consecutive_dead_ticks = 0
                    await rebuild_connection()
        except Exception as e:
            logging.error(f"❌ Connection monitor encountered error: {str(e)}")

        await asyncio.sleep(CONNECTION_CHECK_SEC)


LIVE_AUTO_SWITCH_WAIT_SECONDS = 10 * 60  # Same 10-minute grace period as the demo content script


async def payout_monitor():
    global state
    while True:
        try:
            if state.get("is_running") and state.get("client") and state["client"].is_connected:
                asset = state.get("active_asset", "")
                p_map = getattr(state["client"], 'payouts', {})
                
                # Update stream time watchdog since the library is actively writing to the map
                if p_map:
                    state["last_stream_time"] = time.time()
                
                # Direct, lightweight lookup from the clean library dictionary
                # — kept exactly as before, still fetched every cycle "as
                # usual". This is now used as the FALLBACK, not necessarily
                # the value the pause decision is based on.
                raw = (
                    p_map.get(asset) or
                    p_map.get(asset.lower()) or
                    p_map.get(asset.upper()) or
                    p_map.get(asset.replace("_otc", "")) or
                    p_map.get(asset.replace("_otc", "").lower()) or
                    p_map.get(asset.replace("_otc", "").upper())
                )
                ws_payout = int(float(raw)) if raw is not None else 0

                # state["payout"] always stays the RAW websocket number — the
                # content script reads this back to run its own
                # scraped-vs-websocket comparison, so this must never be
                # overwritten with a derived value or it'd create a feedback
                # loop with itself.
                state["payout"] = ws_payout

                # Defer to the content script's own final decision (scraped
                # vs websocket, chart-match aware) when it has reported
                # something within the last 5 seconds — it polls once a
                # second, so anything older than that means the extension
                # isn't actively reporting right now (tab closed, page
                # reloaded, etc). In that case, fall back to the raw
                # websocket read exactly as before.
                content_payout = state.get("content_payout")
                content_payout_time = state.get("content_payout_time", 0)
                content_is_fresh = (content_payout is not None) and (time.time() - content_payout_time <= 5)
                effective_payout = content_payout if content_is_fresh else ws_payout

                target_threshold = state.get("min_payout", 80)
                state["alerts"] = [a for a in state.get("alerts", []) if "LOW PAYOUT" not in a]
                was_paused = state.get("is_paused", False)

                if effective_payout > 0 and effective_payout < target_threshold:
                    state["is_paused"] = True
                    # NOTE: Never auto-resume if user manually paused
                    source = "content script" if content_is_fresh else "WebSocket"
                    state["alerts"].append(f"⚠️ LOW PAYOUT: {effective_payout}% (via {source})")
                    if not was_paused:  # Only log the actual transition, not every cycle while already paused
                        logging.warning(f"⏸️ AUTO-PAUSED: {asset} payout {effective_payout}% below {target_threshold}% minimum (source: {source})")
                        status_log.info("Paused: payout too low")
                elif effective_payout == 0 and not content_is_fresh:
                    # Only treat this as a hard data-feed-lagging case when we
                    # also have no fresh content-script number to fall back
                    # on — otherwise a momentary empty websocket map
                    # shouldn't force a pause the content script disagrees with.
                    state["is_paused"] = True
                    state["alerts"].append(f"⚠️ LOW PAYOUT: 0% (Data Feed Lagging for {asset})")
                    if not was_paused:
                        logging.warning(f"⏸️ AUTO-PAUSED: {asset} data feed lagging (no payout data from either source)")
                        status_log.info("Paused: payout too low")

                # --- LIVE-ONLY ENGINE-SIDE AUTO-SWITCH ---
                # On demo, the content script scrapes the page's own asset
                # list and proposes a candidate via AUTO_SWITCH_ASSET — a
                # DOM-dependent path. On live there's no need for any of
                # that: the same p_map fetched above already carries many
                # assets' live payouts straight from the websocket feed
                # (confirmed consistent with the real page on live, unlike
                # demo), so the engine can scan it directly and switch
                # itself — no DOM, no content script round-trip at all.
                if state.get("is_demo") is False:
                    if state.get("is_paused") and not state.get("manual_pause", False):
                        if state.get("live_low_payout_since", 0) == 0:
                            state["live_low_payout_since"] = time.time()
                    else:
                        state["live_low_payout_since"] = 0

                    waited_long_enough = (
                        state.get("live_low_payout_since", 0) > 0
                        and (time.time() - state["live_low_payout_since"]) >= LIVE_AUTO_SWITCH_WAIT_SECONDS
                    )
                    throttle_ok = (time.time() - state.get("live_last_auto_switch_attempt", 0)) > 5

                    if waited_long_enough and throttle_ok:
                        state["live_last_auto_switch_attempt"] = time.time()
                        old_asset = state.get("active_asset", "")
                        old_is_otc = "_otc" in old_asset.lower()
                        best_asset, best_payout = None, 0

                        for candidate in ASSETS.keys():
                            if ("_otc" in candidate.lower()) != old_is_otc:
                                continue
                            if candidate == old_asset:
                                continue
                            raw_c = (
                                p_map.get(candidate) or
                                p_map.get(candidate.lower()) or
                                p_map.get(candidate.upper()) or
                                p_map.get(candidate.replace("_otc", "")) or
                                p_map.get(candidate.replace("_otc", "").lower()) or
                                p_map.get(candidate.replace("_otc", "").upper())
                            )
                            if raw_c is None:
                                continue
                            try:
                                cand_payout = int(float(raw_c))
                            except (TypeError, ValueError):
                                continue
                            if cand_payout >= target_threshold and cand_payout > best_payout:
                                best_asset, best_payout = candidate, cand_payout

                        if best_asset:
                            logging.info(
                                f"🔀 LIVE AUTO-SWITCH: {old_asset} ({ws_payout}%) -> {best_asset} ({best_payout}%) "
                                f"[websocket only, no DOM]"
                            )
                            state["active_asset"] = best_asset
                            state.get("bar_tracker", {}).pop(best_asset, None)
                            state.get("last_processed_bar", {}).pop(best_asset, None)
                            state["last_bar_time"] = 0
                            state["is_paused"] = False
                            state["live_low_payout_since"] = 0
                            status_log.info(f"Switched asset: {old_asset} -> {best_asset} (low payout, live auto-switch)")
        except Exception as e:
            logging.error(f"❌ Error in payout calculation loop: {str(e)}")
            
        await asyncio.sleep(3)

import asyncio
import time
import logging

def on_live_tick(data):
    """
    Persistent callback registered via client.subscribe_symbol_stream().

    Confirmed wire format from the library's _on_json_data dispatch is a flat
    dict per tick: {"asset": ..., "time": ..., "price": ...}.

    Unlike the tick-buffer approach in the z-score engines, this builds a
    real OHLC bar from the incoming tick stream, for whichever ONE timeframe
    is currently active (state["chart_tf"]) — set via the UI, same idea as
    switching asset. Only that single timeframe is tracked; switching it
    mid-session starts a fresh bar under the new interval. Each asset keeps
    its own current (still-forming) bar and a short history of CLOSED bars.
    A bar only ever gets added to that history once its time window has
    actually elapsed — nothing here is ever evaluated while still forming,
    which is what avoids the repainting problem discussed for ZigZag.
    """
    global state
    try:
        asset_name = str(data.get("asset", ""))
        price = float(data.get("price", 0))
        tick_time = float(data.get("time", time.time()))
        if not asset_name or price <= 0:
            return

        # 3-DAY TRIAL — checked against PocketOption's own clock (tick_time),
        # never the PC clock. See check_trial_expired() for how.
        if state.get("is_running") and not state.get("_trial_expired"):
            if check_trial_expired(tick_time):
                state["_trial_expired"] = True
                state["is_running"] = False
                state["alerts"].append("🔒 TRIAL EXPIRED: contact the developer for access.")
                logging.warning("🔒 TRIAL EXPIRED (checked against PocketOption's own server time)")
                status_log.info("Trial expired — bot stopped")

        tf = state.get("chart_tf", 5)
        tf_state = state["bar_tracker"].setdefault(asset_name, {"tf": tf, "current": None, "closed": deque(maxlen=3)})

        # If the active timeframe changed since this asset's tracker was
        # created, reset it — bars built under the old interval aren't
        # valid under the new one.
        if tf_state.get("tf") != tf:
            tf_state["tf"] = tf
            tf_state["current"] = None
            tf_state["closed"].clear()

        bucket_start = int(tick_time // tf) * tf
        current = tf_state["current"]

        if current is None or current["start"] != bucket_start:
            # The previous bar's time window has elapsed — it's now closed
            # and safe to evaluate. Push it into history before starting
            # the new one.
            if current is not None:
                tf_state["closed"].append(current)

                # Continuous correlation watch — only for the asset
                # actually being traded right now (not its companions,
                # which also flow through this same callback), and only
                # when it has configured companions at all. See
                # log_correlation_watch() for why this logs every bar
                # close instead of only at trade-signal moments.
                if asset_name == state.get("active_asset"):
                    watch_companions = get_correlation_companions(asset_name)
                    if watch_companions:
                        bar_bullish = current["close"] > current["open"]
                        bar_bearish = current["close"] < current["open"]
                        if bar_bullish or bar_bearish:  # skip perfectly flat bars
                            primary_direction = "call" if bar_bullish else "put"
                            watch_result = check_correlation_agreements(watch_companions, primary_direction)
                            log_correlation_watch({
                                "timestamp": tick_time,
                                "primary_asset": asset_name,
                                "bar_open": current["open"], "bar_high": current["high"],
                                "bar_low": current["low"], "bar_close": current["close"],
                                "primary_bar_direction": primary_direction,
                                **watch_result,
                            })

            tf_state["current"] = {
                "start": bucket_start,
                "open": price, "high": price, "low": price, "close": price,
            }
        else:
            current["high"]  = max(current["high"], price)
            current["low"]   = min(current["low"], price)
            current["close"] = price
    except Exception as e:
        logging.debug(f"on_live_tick parse failed: {e}")


def check_bar_pattern(asset_name):
    """
    Two-bar continuation pattern, evaluated only on CLOSED bars — bar[0] is
    the most recently closed bar, bar[1] is the one before it. Reads
    whichever timeframe is currently active for this asset in bar_tracker
    (set by on_live_tick from state["chart_tf"]).

        LONG:  High[0]>=High[1] AND Low[0]>=Low[1] AND Close[0]>Open[0] AND Close[1]>Open[1]
        SHORT: High[0]<=High[1] AND Low[0]<=Low[1] AND Close[0]<Open[0] AND Close[1]<Open[1]

    Not strict (>=/<=), matching the spec exactly as given — a tied high or
    low still counts. Returns "call", "put", or None. Also returns the
    start-time of bar[0], used by the caller to make sure each closed bar
    only ever gets evaluated once, not re-checked every loop tick.
    """
    tf_state = state.get("bar_tracker", {}).get(asset_name)
    if not tf_state:
        return None, None

    closed = tf_state["closed"]
    if len(closed) < 2:
        return None, None

    bar0, bar1 = closed[-1], closed[-2]   # bar0 = most recent closed, bar1 = one before

    is_long = (bar0["high"] >= bar1["high"] and bar0["low"] >= bar1["low"]
               and bar0["close"] > bar0["open"] and bar1["close"] > bar1["open"])
    is_short = (bar0["high"] <= bar1["high"] and bar0["low"] <= bar1["low"]
                and bar0["close"] < bar0["open"] and bar1["close"] < bar1["open"])

    if is_long:
        return "call", bar0["start"]
    if is_short:
        return "put", bar0["start"]
    return None, bar0["start"]


# --- SHADOW MULTI-PAIR CORRELATION CHECK (added 2026-12-14) ---
# Real pairs only, per explicit instruction — not applied to OTC assets,
# since PocketOption's OTC feed isn't confirmed to preserve real interbank
# correlation relationships the way these real-market pairs do (a direct
# test on the Dec 11 real-pair candle data showed EURUSD/GBPUSD at +0.83
# correlation and EURUSD/USDCHF at -0.52, in the expected directions, but
# on too short a sample to trust outright — hence shadow-logging this
# instead of gating trades on it yet).
#
# Each primary asset maps to a LIST of (companion_asset, relationship)
# pairs — every real pair here can be checked against MORE THAN ONE
# companion at once (e.g. EURUSD against both GBPUSD and USDCHF
# simultaneously), not just a single best one.
#
# Relationships marked "(measured)" were checked directly against real
# Dec 11 candle data; everything else is standard FX market structure,
# not yet independently verified on this broker's own feed — exactly
# why this whole feature stays shadow-logged rather than gating trades.
CORRELATION_PAIRS = {
    "EURUSD": [
        ("GBPUSD", "positive"),   # measured: +0.83
        ("USDCHF", "negative"),  # measured: -0.52
        ("USDCAD", "negative"),
        ("XAUUSD", "positive"),
    ],
    "GBPUSD": [
        ("EURUSD", "positive"),
        ("AUDUSD", "positive"),
    ],
    "USDCHF": [
        ("EURUSD", "negative"),
        ("USDJPY", "positive"),
    ],
    "USDJPY": [
        ("USDCHF", "positive"),
    ],
    "AUDUSD": [
        ("NZDUSD", "positive"),
        ("USDCAD", "negative"),  # measured: -0.61
        ("GBPUSD", "positive"),
    ],
    "NZDUSD": [
        ("AUDUSD", "positive"),
    ],
    "USDCAD": [
        ("AUDUSD", "negative"),
        ("EURUSD", "negative"),
        ("USCrude", "negative"),
        ("UKBrent", "negative"),
    ],
    "XAUUSD": [
        ("EURUSD", "positive"),
    ],
    "USCrude": [
        ("USDCAD", "negative"),
    ],
    "UKBrent": [
        ("USDCAD", "negative"),
    ],
}


def get_correlation_companions(asset_name):
    """Returns a list of (companion_asset, relationship) tuples for a real
    pair with known companions, or [] for anything else (OTC assets
    included — looked up by exact key, and no OTC asset is a key in
    CORRELATION_PAIRS)."""
    if "_otc" in str(asset_name).lower():
        return []
    return CORRELATION_PAIRS.get(asset_name, [])


def check_correlation_agreements(companions, primary_signal):
    """
    Shadow check only — never blocks a trade. Runs the same per-companion
    check as before, but now across EVERY companion configured for this
    asset at once (e.g. EURUSD checked against GBPUSD AND USDCHF
    simultaneously), then rolls them up into one overall verdict.

    Per companion, looks at up to the last 3 CLOSED bars already being
    tracked for it (populated by on_live_tick() the same way the primary
    asset's own bars are, once the engine is also subscribed to that
    companion's stream) and checks how many agree with what its
    relationship predicts given the primary's own signal direction:
      - positive relationship: companion should move the SAME way
        (call -> expect companion bar bullish, put -> expect bearish)
      - negative relationship: companion should move the OPPOSITE way
        (call -> expect companion bar bearish, put -> expect bullish)
    A bar counts as "agreeing" by its own close-vs-open direction. Flat
    bars (close == open) don't count either way. A companion needs at
    least 2 closed bars to get a verdict at all; fewer than that counts
    as "insufficient_data" for that one companion and is left out of the
    overall tally entirely (not counted as agree OR disagree).

    Returns a dict ready to merge into trade_meta:
      - corr_details: human-readable summary of every companion checked,
        e.g. "GBPUSD+:agree(3/3)|USDCHF-:disagree(1/3)|XAUUSD+:insufficient_data"
      - corr_total_checked: how many companions actually produced a
        usable agree/disagree verdict (insufficient_data excluded)
      - corr_total_agree: how many of those agreed
      - corr_overall_verdict: "agree" if more than half of the usable
        companions agreed, "disagree" otherwise, "insufficient_data" if
        none produced a usable verdict (including when this asset has no
        configured companions at all).
    """
    result = {
        "corr_details": "",
        "corr_total_checked": 0,
        "corr_total_agree": 0,
        "corr_overall_verdict": "insufficient_data",
    }
    if not companions:
        return result

    detail_parts = []
    total_checked = 0
    total_agree = 0

    for companion_asset, relationship in companions:
        sign = "+" if relationship == "positive" else "-"
        tf_state = state.get("bar_tracker", {}).get(companion_asset)
        closed_bars = list(tf_state["closed"])[-3:] if (tf_state and tf_state.get("closed")) else []

        if len(closed_bars) < 2:
            detail_parts.append(f"{companion_asset}{sign}:insufficient_data")
            continue

        expect_bullish = (
            (relationship == "positive" and primary_signal == "call")
            or (relationship == "negative" and primary_signal == "put")
        )

        agree_count = 0
        for bar in closed_bars:
            bar_bullish = bar["close"] > bar["open"]
            bar_bearish = bar["close"] < bar["open"]
            if expect_bullish and bar_bullish:
                agree_count += 1
            elif not expect_bullish and bar_bearish:
                agree_count += 1

        # Matches the proposal's own rule: "at least 2 of the last 3" agree.
        verdict = "agree" if agree_count >= 2 else "disagree"
        detail_parts.append(f"{companion_asset}{sign}:{verdict}({agree_count}/{len(closed_bars)})")
        total_checked += 1
        if verdict == "agree":
            total_agree += 1

    result["corr_details"] = "|".join(detail_parts)
    result["corr_total_checked"] = total_checked
    result["corr_total_agree"] = total_agree
    if total_checked == 0:
        result["corr_overall_verdict"] = "insufficient_data"
    else:
        result["corr_overall_verdict"] = "agree" if total_agree * 2 > total_checked else "disagree"
    return result


SIGNAL_LOG_PATH = "signal_log.csv"
_SIGNAL_LOG_FIELDS = [
    "timestamp", "asset", "timeframe", "direction", "stake", "trade_id",
    "outcome", "net_profit", "step",
    "bar0_open", "bar0_high", "bar0_low", "bar0_close",
    "bar1_open", "bar1_high", "bar1_low", "bar1_close",
    # --- SHADOW MULTI-PAIR CORRELATION LOGGING (added 2026-12-14) ---
    # Pure logging, never gates a trade. Records what a correlation-based
    # confirmation filter WOULD have said at the moment each real signal
    # fired, so we can measure afterward (same way the bar-pattern lead
    # and the hour-of-day lead were measured) whether it actually would
    # have helped before ever letting it block a real trade. Real pairs
    # only for now, per explicit instruction — OTC pricing isn't confirmed
    # to preserve real interbank correlation relationships.
    "corr_details", "corr_total_checked", "corr_total_agree", "corr_overall_verdict",
]


def log_trade_csv(row: dict):
    """
    Append one resolved trade + the signal meta that triggered it to a
    flat CSV, for backtesting/calibration (e.g. real win rate by regime,
    by z-score bucket, signals-per-minute vs Z_THRESHOLD, etc).
    One row per trade, written at resolution time in
    background_order_watchdog -- not at signal time, so it always
    reflects an actual placed trade with a known outcome.
    """
    try:
        file_exists = os.path.exists(SIGNAL_LOG_PATH)
        with open(SIGNAL_LOG_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=_SIGNAL_LOG_FIELDS)
            if not file_exists:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in _SIGNAL_LOG_FIELDS})
    except Exception as e:
        logging.debug(f"log_trade_csv failed: {e}")


# --- CONTINUOUS CORRELATION WATCH LOG (added 2026-12-14) ---
# signal_log.csv only gets a correlation verdict at the rare moments a
# real trade actually fires. But the engine is already building a fresh
# bar for the primary asset AND its companions every single minute,
# trade or not — this captures that every time, independent of whether
# any trade happened, so the correlation PREMISE itself (does it hold at
# all) can be checked fast with dozens of data points per hour instead
# of waiting on sparse trade signals. Whether it predicts wins still
# needs real trade outcomes (that's what signal_log.csv is for) — this
# file answers the separate, faster question first.
CORR_WATCH_LOG_PATH = "correlation_watch.csv"
_CORR_WATCH_FIELDS = [
    "timestamp", "primary_asset", "bar_open", "bar_high", "bar_low", "bar_close",
    "primary_bar_direction", "corr_details", "corr_total_checked",
    "corr_total_agree", "corr_overall_verdict",
]


def log_correlation_watch(row: dict):
    """One row per CLOSED bar of a correlation-tracked primary asset —
    see on_live_tick's bar-close branch for where this gets called."""
    try:
        file_exists = os.path.exists(CORR_WATCH_LOG_PATH)
        with open(CORR_WATCH_LOG_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=_CORR_WATCH_FIELDS)
            if not file_exists:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in _CORR_WATCH_FIELDS})
    except Exception as e:
        logging.debug(f"log_correlation_watch failed: {e}")


def ensure_asset_accepted(asset):
    """The library refuses to trade any asset missing from its built-in list
    (constants.ASSETS) with "Invalid asset: X", even when PocketOption itself
    offers it (the list lags behind the broker, e.g. real-market AUDCAD). The
    order message only carries the asset NAME, so the list is just a gate.
    If the server is currently listing the asset (it sends a payout for every
    asset it offers), add it to the list for this session. Returns True if the
    asset is now accepted."""
    try:
        if asset in ASSETS:
            return True
        payouts = getattr(state.get("client"), "payouts", None) or {}
        if asset in payouts:
            used = [v for v in ASSETS.values() if isinstance(v, int)]
            ASSETS[asset] = (max(used) + 1) if used else 1
            logging.info(f"➕ '{asset}' is not in the library's built-in asset list, but PocketOption lists it. Added it for this session.")
            return True
    except Exception as e:
        logging.debug(f"ensure_asset_accepted failed: {e}")
    return False


async def place_new_order(asset, stake, direction, meta=None):
    """An unblocked, production-grade execution hand.

    Launches a dedicated background watchdog for the trade outcome so the main
    loop can continue running.
    """
    global state
    
    # 1. Structural activity guardrail
    if state.get("is_paused") or not state.get("is_running"): 
        return "BLOCKED"
    
    target_asset = format_asset(asset)
    api_dir = "call" if str(direction).lower() in ["call", "buy", "up"] else "put"
    
    try:
        # 2. Extract account snapshot cleanly
        account_info = await state["client"].get_balance()
        if hasattr(account_info, 'balance'):
            state["pre_trade_balance"] = float(account_info.balance)
        elif isinstance(account_info, dict):
            state["pre_trade_balance"] = float(account_info.get("balance", 0) or account_info.get("data", {}).get("balance", 0))
        else:
            state["pre_trade_balance"] = float(account_info)

        logging.info(f"🎯 EXOTIC EXECUTION: {api_dir.upper()} | {target_asset} | ${stake:.2f}")

        # 2b. REAL FUNDS GUARDRAIL — checked against the actual account
        # balance just fetched above, not the bot's internal virtual
        # tracking. If the real account can't actually cover this stake,
        # refuse outright and never call place_order() at all. This is
        # what stops a trade from ever being sent when there's nothing
        # real behind it, regardless of what the virtual goal-tracking
        # thinks is available.
        if state["pre_trade_balance"] < stake:
            logging.warning(
                f"🚫 INSUFFICIENT REAL FUNDS: balance ${state['pre_trade_balance']:.2f} "
                f"< stake ${stake:.2f}. Trade refused, bot stopped."
            )
            state["alerts"].append(
                f"🚫 INSUFFICIENT REAL FUNDS: balance ${state['pre_trade_balance']:.2f} "
                f"is less than the ${stake:.2f} stake. Bot stopped."
            )
            state["is_running"] = False
            state["is_trading"] = False  # Safe unlock
            status_log.info("Stopped: ran out of funds for next stake")
            return "INSUFFICIENT_FUNDS"

        # 3. Fire the order instantly
        ensure_asset_accepted(target_asset)
        sent_at = time.time()
        state["order_error"] = None
        order_task = asyncio.ensure_future(
            state["client"].place_order(target_asset, stake, api_dir, state["duration"]))
        refusal = None
        try:
            while not order_task.done():
                err = state.get("order_error")
                if err and err["time"] >= sent_at and err["asset"] == target_asset:
                    refusal = err
                    break
                await asyncio.sleep(0.05)
        finally:
            if not order_task.done():
                order_task.cancel()
                try:
                    await order_task
                except BaseException:
                    pass

        if refusal:
            code = refusal["error"]
            hint = {"IncorrectExpTime": f"{target_asset} does not offer a {state.get('duration')}s expiry. "
                                        "Change EXP (S) to an expiry this asset allows."}.get(code, "")
            state["refusals_in_row"] = state.get("refusals_in_row", 0) + 1
            logging.error(f"🚫 ORDER REFUSED BY POCKETOPTION: {code} | {target_asset} | ${stake:.2f}. {hint} "
                          f"(no trade was placed; ladder unchanged; refusal {state['refusals_in_row']} in a row)")
            state["is_trading"] = False
            if state["refusals_in_row"] >= 3:
                msg = f"🛑 STOPPED: PocketOption refused 3 orders in a row ({code}). {hint}"
                logging.error(msg)
                state["alerts"].append(msg)
                state["is_running"] = False
            return "REFUSED"

        order = order_task.result()
        
        if not order:
            logging.error(f"❌ ORDER REFUSED: {target_asset}")
            state["is_trading"] = False  # Safe unlock
            return "REFUSED"
            
        if isinstance(order, dict):
            trade_id = order.get('id') or order.get('order_id')
        else:
            trade_id = getattr(order, 'id', getattr(order, 'order_id', None))
            
        if not trade_id:
            logging.error(f"⚠️ ID ERROR: Order failed or missed by broker.")
            state["is_trading"] = False  # Safe unlock
            return "ID_MISSING"
            
        logging.info(f"✅ ORDER PLACED: ID {trade_id}. Tracking initialized in background...")
        state["refusals_in_row"] = 0

        # Record this trade on disk so its result can still be recovered if the
        # bot loses track of it (blackout, sleep, crash, long disconnect).
        try:
            placed_at = time.time()
            dur = int(state.get("duration", 5))
            # Earlier identical trades whose row on the page would sit in the same
            # minute(s) as this one — the page shows time to the minute only, and
            # we don't know whether it shows open or close time, so either counts.
            # (Over-counting is the safe direction: it can only make the later
            # lookup decline to answer, never answer wrongly.)
            mins = set(range(int((placed_at - 2) // 60), int((placed_at + dur + 2) // 60) + 1))
            known_before = sum(
                1 for t in state["recent_trades"]
                if t["asset"] == target_asset and t["direction"] == api_dir
                and abs(t["stake"] - stake) < 0.005
                and (int(t["placed_at"] // 60) in mins
                     or int((t["placed_at"] + t["duration"]) // 60) in mins)
            )
            state["recent_trades"].append({"asset": target_asset, "direction": api_dir,
                                           "stake": float(stake), "placed_at": placed_at,
                                           "duration": dur})
            pending = {
                "trade_id": str(trade_id), "asset": target_asset, "direction": api_dir,
                "stake": float(stake), "placed_at": placed_at, "duration": dur,
                "step": int((meta or {}).get("step", state.get("current_step", 0))),
                "daily_profit": float(state.get("daily_profit", 0.0)),
                "consecutive_losses": int(state.get("consecutive_losses", 0)),
                "known_before": known_before,
                "meta": meta or {},
                # Persisted (not just kept in memory) so that if the process
                # restarts with this trade still in flight, run_startup_recovery()
                # can fall back to a balance-delta check when the page lookup
                # can't confirm the result — instead of being stuck with no way
                # to tell WIN from LOSS and silently repeating the same stake.
                "pre_trade_balance": state.get("pre_trade_balance"),
            }
            state["pending_trade"] = pending
            save_pending_trade(pending)
        except Exception as pend_err:
            logging.debug(f"pending-trade record failed: {pend_err}")

        # 4. CRITICAL: Spin up a non-blocking tracking worker task
        # This keeps the current execution task active for less than 500ms total!
        asyncio.create_task(background_order_watchdog(trade_id, stake, meta or {}))
        return "TRACKING"

    except Exception as e:
        logging.error(f"🚨 ORDER HAND EXCEPTION: {str(e)}")
        state["is_trading"] = False  # Safe unlock
        return "ERROR"

async def background_order_watchdog(trade_id, stake, meta=None):
    """Monitors an active trade in the background.

    Updates Martingale levels and unlocks the trading state upon completion.
    """
    global state
    max_wait = state.get("duration", 60) + 15
    start_time = asyncio.get_event_loop().time()
    last_outcome = None
    resolved = False   # Only True once a result has genuinely been applied —
                       # lets the finally block clear pending_trade.json without
                       # wiping it on a shutdown that cancels this task mid-trade

    # Defined BEFORE the try block, not inside it. Previously these were
    # only set partway through the try block (after the timeout check),
    # so if check_win() never resolved in time, the TimeoutError raised
    # before reaching this line — jumping straight to the except block's
    # fallback logic, which then crashed referencing asset_name before it
    # had ever been assigned. Confirmed from a real crash log: the
    # fallback correctly determined and logged the LOSS outcome, then
    # crashed one line later on `if asset_name:`.
    meta = meta or {}
    asset_name = meta.get("asset", state.get("active_asset", ""))

    # This trade's own record, captured NOW. place_new_order() saved it just
    # before starting this watchdog. Re-reading the shared slot later is unsafe:
    # if anything else gets recorded in the meantime, the slot no longer holds
    # this trade (that is exactly how the page lookup got skipped in the test).
    my_pend = state.get("pending_trade")
    if not (my_pend and str(my_pend.get("trade_id")) == str(trade_id)):
        my_pend = None

    try:
        # Polling runs concurrently within this isolated background task wrapper
        while (asyncio.get_event_loop().time() - start_time) < max_wait:
            # The library's check_win() blocks for up to 300 seconds on its own
            # (it only gives up after 5 minutes), which used to keep this loop
            # stuck far past max_wait and delay every fallback by minutes.
            # Cap each call to the time this trade actually has left.
            remaining = max_wait - (asyncio.get_event_loop().time() - start_time)
            try:
                res = await asyncio.wait_for(state["client"].check_win(trade_id), timeout=max(remaining, 1.0))
            except asyncio.TimeoutError:
                break
            if res and any(s in str(res.get('status','')).lower() for s in ["win", "loss", "lose", "draw", "equal", "closed"]):
                last_outcome = res
                break
            await asyncio.sleep(1.5)  # Safe delay to protect against network rate limits
            
        if not last_outcome:
            raise TimeoutError("Trade resolution message delayed past designated safety margins.")

        # Parse final outcome string attributes safely
        status_str = str(last_outcome.get('status', '')).lower()
        raw_payout = float(last_outcome.get('profit', 0))
        is_actually_tie = any(x in status_str for x in ["draw", "tie", "equal"]) or (raw_payout == 0.0 and "win" not in status_str and "loss" not in status_str)

        def _update_asset_stats(outcome_key):
            """Record win/loss for per-asset adaptive calibration."""
            if not asset_name:
                return
            s = state.setdefault("asset_stats", {}).setdefault(asset_name, {"wins": 0, "losses": 0, "draws": 0})
            s[outcome_key] = s.get(outcome_key, 0) + 1

        if is_actually_tie:
            logging.info(f"🔄 CONTRACT RESOLVED [DRAW] | ID: {trade_id}")
            status_log.info("Trade draw")
            _update_asset_stats("draws")
            # Stake was deducted when trade fired — add it back on a draw
            # since neither side won and the full stake should be returned.
            state["daily_profit"] += stake
            log_trade_csv({**meta, "timestamp": time.time(), "stake": stake,
                           "trade_id": trade_id, "outcome": "DRAW", "net_profit": 0})
            # Draw: leave consecutive_losses unchanged, don't reset it
        elif "win" in status_str or raw_payout > stake:
            state["last_raw_payout"] = raw_payout if raw_payout > stake else (raw_payout + stake)
            # Stake was already deducted when trade fired. Add back the full
            # payout (stake + profit), not just the profit portion.
            state["daily_profit"] += state["last_raw_payout"]
            net = state["last_raw_payout"] - stake
            logging.info(f"💰 CONTRACT RESOLVED [WIN] | ID: {trade_id} | Net: +${net:.2f}")
            status_log.info("Trade won")
            _update_asset_stats("wins")
            log_trade_csv({**meta, "timestamp": time.time(), "stake": stake,
                           "trade_id": trade_id, "outcome": "WIN", "net_profit": net})
            state["current_step"] = 0
            state["consecutive_losses"] = 0   # reset streak on win
        else:
            # Stake already deducted when trade fired — do NOT deduct again here.
            # Only increment the step and streak counters.
            state["current_step"] += 1
            state["consecutive_losses"] = state.get("consecutive_losses", 0) + 1
            logging.info(f"📉 CONTRACT RESOLVED [LOSS] | ID: {trade_id} | Net: -${stake:.2f} | Now on Step {state['current_step']} | Streak: {state['consecutive_losses']}")
            status_log.info("Trade lost")
            _update_asset_stats("losses")
            log_trade_csv({**meta, "timestamp": time.time(), "stake": stake,
                           "trade_id": trade_id, "outcome": "LOSS", "net_profit": -stake})
            
            # NEXT STEP BALANCE CHECK — only after loss confirmed
            virtual_balance = state.get("funds_to_risk", 0) + state.get("daily_profit", 0)
            current_step = state["current_step"]

            if current_step >= len(state["multipliers"]):
                # Max levels reached — alert and stop
                alert_msg = f"🛑 MAX LEVELS REACHED: Lost on Step {current_step}. Bot stopped. Balance remaining: ${virtual_balance:.2f}"
                state["alerts"].append(alert_msg)
                state["is_running"] = False
                logging.warning(alert_msg)
                status_log.info("Stopped: ran out of funds for next stake")
            else:
                # Calculate cumulative stake for next step
                next_stake = round(float(state["base_amount"]), 2)
                for i in range(current_step):
                    try:
                        mult = float(state["multipliers"][i]) if i < len(state["multipliers"]) else 1.0
                        if mult <= 0: break
                        next_stake = round(next_stake * mult, 2)
                    except:
                        pass
                if next_stake > virtual_balance:
                    alert_msg = (
                        f"🚨 INSUFFICIENT BALANCE: "
                        f"Lost on Step {current_step} (Stake was ${stake:.2f}). "
                        f"Next Step {current_step + 1} requires ${next_stake:.2f} "
                        f"but only ${virtual_balance:.2f} remaining. Bot stopped."
                    )
                    state["alerts"].append(alert_msg)
                    state["is_running"] = False
                    logging.warning(alert_msg)
                    status_log.info("Stopped: ran out of funds for next stake")
        resolved = True

    except Exception as err:
        logging.error(f"🚨 WATCHDOG ENCOUNTERED ERROR: {err}. Looking for the result on the page before falling back to the balance check...")

        # FIRST CHOICE: read the trade's real result off PocketOption's own
        # Closed list. Only if the page gives one clear answer is it used;
        # otherwise we drop through to the balance comparison exactly as before.
        try:
            if my_pend:
                page_res = await request_page_result(my_pend)
                if page_res and page_res.get("outcome") in ("WIN", "LOSS", "DRAW"):
                    apply_recovered_result(my_pend, page_res, source="page")
                    resolved = True
                    return
            else:
                logging.warning("⚠️ No saved record for this trade, so the page can't be searched for it.")
        except Exception as page_err:
            logging.error(f"⚠️ Page result lookup failed: {page_err}")

        logging.warning("↩️ Falling back to the account-balance comparison.")
        try:
            # Fallback balance recovery mechanism
            account_data = await asyncio.wait_for(state["client"].get_balance(), timeout=5.0)
            if hasattr(account_data, 'balance'):
                remote_balance = float(account_data.balance)
            elif isinstance(account_data, dict):
                remote_balance = float(account_data.get("balance", 0) or account_data.get("data", {}).get("balance", 0))
            else:
                remote_balance = float(account_data)
                
            pre_balance = state.get("pre_trade_balance", remote_balance)
            
            if abs(remote_balance - pre_balance) < 0.01:
                logging.info(f"🔄 FALLBACK DETECTED: [DRAW] for ID {trade_id}")
                status_log.info("Trade draw")
                if asset_name:
                    state.setdefault("asset_stats", {}).setdefault(asset_name, {"wins":0,"losses":0,"draws":0})["draws"] = \
                        state["asset_stats"][asset_name].get("draws",0) + 1
            elif remote_balance > pre_balance:
                profit_delta = remote_balance - pre_balance
                state["daily_profit"] += profit_delta
                logging.info(f"💰 FALLBACK DETECTED: [WIN] for ID {trade_id} | Net: +${profit_delta:.2f}")
                status_log.info("Trade won")
                state["current_step"] = 0
                state["consecutive_losses"] = 0
                if asset_name:
                    state.setdefault("asset_stats", {}).setdefault(asset_name, {"wins":0,"losses":0,"draws":0})["wins"] = \
                        state["asset_stats"][asset_name].get("wins",0) + 1
            else:
                state["daily_profit"] -= stake
                state["current_step"] += 1
                state["consecutive_losses"] = state.get("consecutive_losses", 0) + 1
                logging.info(f"📉 FALLBACK DETECTED: [LOSS] for ID {trade_id} | Net: -${stake:.2f} | Now on Step {state['current_step']} | Streak: {state['consecutive_losses']}")
                status_log.info("Trade lost")
                if asset_name:
                    state.setdefault("asset_stats", {}).setdefault(asset_name, {"wins":0,"losses":0,"draws":0})["losses"] = \
                        state["asset_stats"][asset_name].get("losses",0) + 1
                
                # NEXT STEP BALANCE CHECK — only after loss confirmed
                virtual_balance = state.get("funds_to_risk", 0) + state.get("daily_profit", 0)
                current_step = state["current_step"]

                if current_step >= len(state["multipliers"]):
                    alert_msg = f"🛑 MAX LEVELS REACHED: Lost on Step {current_step}. Bot stopped. Balance remaining: ${virtual_balance:.2f}"
                    state["alerts"].append(alert_msg)
                    state["is_running"] = False
                    logging.warning(alert_msg)
                    status_log.info("Stopped: ran out of funds for next stake")
                else:
                    next_stake = round(float(state["base_amount"]), 2)
                    for i in range(current_step):
                        try:
                            mult = float(state["multipliers"][i]) if i < len(state["multipliers"]) else 1.0
                            if mult <= 0: break
                            next_stake = round(next_stake * mult, 2)
                        except:
                            pass
                    if next_stake > virtual_balance:
                        alert_msg = (
                            f"🚨 INSUFFICIENT BALANCE: "
                            f"Lost on Step {current_step} (Stake was ${stake:.2f}). "
                            f"Next Step {current_step + 1} requires ${next_stake:.2f} "
                            f"but only ${virtual_balance:.2f} remaining. Bot stopped."
                        )
                        state["alerts"].append(alert_msg)
                        state["is_running"] = False
                        logging.warning(alert_msg)
                        status_log.info("Stopped: ran out of funds for next stake")
            resolved = True
        except Exception as fallback_err:
            logging.critical(f"❌ RECOVERY SHIELD CRITICAL FAILURE: {fallback_err}")
            
    finally:
        # ALWAYS RELEASE LOCK: Ensure your system state is reset regardless of how the trade concludes
        state["is_trading"] = False
        if resolved:
            clear_pending_trade(trade_id)

import json
import logging

async def strategy_loop():
    global state
    last_requested_asset = None
    last_requested_tf = None
    last_requested_companions = set()  # Shadow correlation-check subscriptions — can be several at once now
    target_announced = False   # So "TARGET REACHED" is logged once, not every second

    while True:
        if state["daily_profit"] >= state["daily_goal"]:
            state["is_running"] = False
            if not target_announced:
                logging.info("🎯 TARGET REACHED: Stopping bot.")
                status_log.info("Daily target reached — bot stopped")
                target_announced = True
            await asyncio.sleep(1)
            continue
        target_announced = False   # Back under target (e.g. after a new SYNC) — announce again next time it's reached

        if (state.get("is_running") and 
            not state.get("is_paused") and 
            state.get("client") and 
            state["client"].is_connected and 
            not state.get("is_trading")):
            
            try:
                asset_str = format_asset(state["active_asset"])
                chart_tf = state.get("chart_tf", 5)
                if not is_valid_timeframe(chart_tf):
                    chart_tf = 5
                    state["chart_tf"] = 5

                # --- SINGLE SOURCE OF TRUTH — same deference rule as
                # payout_monitor(): trust the content script's own scraped-
                # vs-websocket decision when it's been reported within the
                # last 5 seconds, otherwise fall back to the raw websocket
                # read.
                content_payout = state.get("content_payout")
                content_payout_time = state.get("content_payout_time", 0)
                content_is_fresh = (content_payout is not None) and (time.time() - content_payout_time <= 5)
                checked_payout = content_payout if content_is_fresh else state.get("payout", 0)

                min_payout = state.get("min_payout", 80) 

                if checked_payout < min_payout:
                    if int(asyncio.get_event_loop().time()) % 10 == 0:
                        source = "content script" if content_is_fresh else "WebSocket"
                        logging.warning(f"⏸️ PAYOUT PAUSE: {asset_str} at {checked_payout}% (Requires {min_payout}%, source: {source})")
                    await asyncio.sleep(1)
                    continue

                # ASSET/TIMEFRAME SWITCH: resubscribe whenever either the
                # active asset OR the active timeframe changes — same idea
                # as asset-switching in the other engines, just now also
                # covering a mid-session timeframe change. on_live_tick()
                # resets its own bar tracker for this asset automatically
                # when it notices chart_tf has changed.
                if asset_str != last_requested_asset or chart_tf != last_requested_tf:
                    try:
                        if last_requested_asset:
                            state["client"].unsubscribe_symbol_stream(last_requested_asset, on_live_tick)
                        await state["client"].subscribe_symbol_stream(asset_str, chart_tf, on_live_tick)
                        last_requested_asset = asset_str
                        last_requested_tf = chart_tf
                        logging.info(f"📡 SUBSCRIBED: {asset_str} ({chart_tf}s bars)")
                    except Exception as e:
                        logging.error(f"⚠️ Subscription Failed: {e}")
                        last_requested_asset = None  # Retry next loop

                    # Shadow correlation companions — real pairs only (see
                    # CORRELATION_PAIRS). An asset can now have SEVERAL
                    # companions at once (e.g. EURUSD -> GBPUSD AND
                    # USDCHF), so this diffs the needed set against what's
                    # currently subscribed: unsubscribes whatever's no
                    # longer needed, subscribes whatever's new. Purely for
                    # logging — check_correlation_agreements() never
                    # blocks a trade, it only annotates signal_log.csv.
                    needed_companions = {c for c, _rel in get_correlation_companions(asset_str)}
                    to_drop = last_requested_companions - needed_companions
                    to_add = needed_companions - last_requested_companions
                    try:
                        for dropped in to_drop:
                            state["client"].unsubscribe_symbol_stream(dropped, on_live_tick)
                        for added in to_add:
                            await state["client"].subscribe_symbol_stream(added, chart_tf, on_live_tick)
                            logging.info(f"📡 SHADOW CORR SUBSCRIBED: {added} ({chart_tf}s bars) for {asset_str}")
                        last_requested_companions = needed_companions
                    except Exception as e:
                        logging.error(f"⚠️ Shadow correlation subscription failed: {e}")
                        last_requested_companions = set()  # Retry next loop

                    state["last_bar_time"] = 0
                    await asyncio.sleep(1.5)

                try:
                    current_time = asyncio.get_event_loop().time()

                    # --- BRAIN CENTER: SHIFT-BY-1 MARTINGALE ARITHMETIC ---
                    if state["current_step"] == 0:
                        stake = round(state["base_amount"], 2)
                    else:
                        stake = round(float(state["base_amount"]), 2)
                        for i in range(state["current_step"]):
                            try:
                                mult = float(state["multipliers"][i]) if i < len(state["multipliers"]) else 1.0
                                if mult <= 0:
                                    state["is_running"] = False
                                    alert_msg = (f"🛑 STOPPED: Multiplier at box {i+1} is 0 (or negative), so the "
                                                 f"recovery ladder can't continue past step {i+1}. Fix that box's "
                                                 f"multiplier, or the bot will stop here every time a streak reaches "
                                                 f"this depth.")
                                    state["alerts"].append(alert_msg)
                                    logging.warning(alert_msg)
                                    status_log.info(f"Stopped: multiplier at box {i+1} is non-positive")
                                    break
                                stake = round(stake * mult, 2)
                            except:
                                pass

                    state["current_stake"] = stake

                    # -----------------------------------------------------------
                    # 3-LOSS PAUSE: after 3 consecutive losses, pause 60 seconds
                    # then resume at the EXACT same step — no reset, no ladder
                    # change.
                    # -----------------------------------------------------------
                    if state.get("consecutive_losses", 0) >= 3:
                        logging.warning(f"⏸️ 3 CONSECUTIVE LOSSES: Pausing 60s. Resuming at Step {state['current_step']} (no reset)...")
                        state["consecutive_losses"] = 0
                        await asyncio.sleep(60)
                        logging.info(f"▶️ RESUMING: Back at Step {state['current_step']} | Stake: ${stake}")
                        continue

                    in_cooldown = (current_time - state.get("last_trade_time", 0)) <= 15

                    # -----------------------------------------------------------
                    # BAR PATTERN CHECK — the single active asset/timeframe
                    # only. Tracks the start-time of the last bar already
                    # evaluated, so a closed bar is only ever checked once —
                    # but if the pattern is still true on the NEXT closed
                    # bar (a genuinely new event), it fires again.
                    # -----------------------------------------------------------
                    if not in_cooldown and not state.get("is_paused"):
                        signal, bar0_start = check_bar_pattern(asset_str)
                        last_seen = state["last_processed_bar"].get(asset_str)

                        if bar0_start is not None and bar0_start != last_seen:
                            state["last_processed_bar"][asset_str] = bar0_start

                            if signal:
                                tf_state = state["bar_tracker"][asset_str]
                                bar0, bar1 = tf_state["closed"][-1], tf_state["closed"][-2]

                                state["last_trade_time"] = current_time
                                state["is_trading"] = True

                                logging.info(f"🎯 SIGNAL: {signal.upper()} | {chart_tf}s bar | {state.get('duration', chart_tf)}s expiry | Level: {state['current_step'] + 1} | Stake: ${stake}")

                                state["daily_profit"] -= stake

                                # Shadow correlation check — logged only, never
                                # gates this trade. See check_correlation_agreements().
                                corr_companions = get_correlation_companions(asset_str)
                                corr_result = check_correlation_agreements(corr_companions, signal)
                                if corr_companions:
                                    logging.info(
                                        f"🔎 SHADOW CORR: {asset_str} {signal.upper()} -> "
                                        f"{corr_result['corr_overall_verdict']} "
                                        f"({corr_result['corr_total_agree']}/{corr_result['corr_total_checked']} companions agree) "
                                        f"[{corr_result['corr_details']}]"
                                    )

                                trade_meta = {
                                    "asset": asset_str, "timeframe": chart_tf, "direction": signal,
                                    "step": state["current_step"],
                                    "bar0_open": bar0["open"], "bar0_high": bar0["high"],
                                    "bar0_low": bar0["low"],   "bar0_close": bar0["close"],
                                    "bar1_open": bar1["open"], "bar1_high": bar1["high"],
                                    "bar1_low": bar1["low"],   "bar1_close": bar1["close"],
                                    **corr_result,
                                }

                                placed = await place_new_order(asset_str, stake, signal, meta=trade_meta)

                                # A placed trade keeps the lock until its result is known —
                                # background_order_watchdog releases it when it finishes.
                                # Releasing it here (as before) let a new trade fire 15s later
                                # on top of one whose result was still missing. Anything that
                                # did NOT result in a tracked trade releases it right away.
                                if placed != "TRACKING":
                                    # No real order ever reached PocketOption (refused,
                                    # out of funds, a validation/exception error, etc.) —
                                    # so the stake taken out above never actually left the
                                    # account. Put it back, or the bot's own profit/step
                                    # tracking silently drifts from reality: it would show
                                    # a loss on the extension for a trade that never
                                    # happened and never appears on PocketOption's own
                                    # trade page at all.
                                    state["daily_profit"] += stake
                                    state["is_trading"] = False

                # Handle timeout blocks safely without force-breaking token alignments
                except (asyncio.TimeoutError, AttributeError):
                    pass
            
            except Exception as e:
                logging.error(f"⚠️ Loop Error: {e}")
                state["is_trading"] = False  
                await asyncio.sleep(1)
                    
        await asyncio.sleep(0.05) # Stabilized to 50ms polling to avoid overloading local CPU threads


async def handle_request(request):
    global state
    try:
        data = await request.json()
        action = data.get('action')
        
        # Helper to prevent 'NoneType' crashes
        def safe_int(val, default=0):
            try:
                if val is None or val == "": return default
                return int(float(val))
            except Exception: return default

        if action not in ('STATUS', 'AUTO_RESUME'):   # AUTO_RESUME repeats every second while manually paused; its real transitions are logged below
            logging.info(f"📥 UI ACTION: {action} | Asset: {data.get('asset')} | Min Payout: {data.get('min_payout')}")

        # --- 1. SYNC & START ACTION ---
        if action == 'SYNC':
            new_min = safe_int(data.get('min_payout'), 90)
            target_asset = format_asset(data.get('asset', 'EURUSD_otc'))

            # --- DEMO-ONLY GATE ---
            # Reads the real value straight out of the pasted SSID (same
            # check used later to configure the client) and refuses to
            # proceed at all if it isn't clearly demo. No client is created,
            # no connection is attempted — this engine simply never accepts
            # a live session, full stop.
            #
            # (Briefly lifted on 2026-12-12 to confirm live-vs-demo payout
            # consistency, as agreed — test passed, gate restored.)
            incoming_ssid = data.get('ssid', '')
            if not detect_demo_from_ssid(incoming_ssid):
                logging.warning("🚫 LIVE SSID REJECTED: this engine only runs demo sessions.")
                return web.json_response({
                    "status": "error",
                    "message": "This bot only runs on demo accounts. Live sessions are not accepted."
                }, status=403)

            # Reject an invalid timeframe outright rather than silently
            # Reject a nonsensical value (zero, negative) outright, but
            # otherwise accept any timeframe — no hardcoded list to fall
            # out of sync with what PocketOption actually offers.
            requested_tf = int(data.get('chart_tf', 5))
            try:
                requested_duration = int(float(data.get('duration')))
            except Exception:
                requested_duration = requested_tf
            if requested_duration <= 0:
                requested_duration = requested_tf
            if not is_valid_timeframe(requested_tf):
                return web.json_response({
                    "status": "error",
                    "message": f"'{requested_tf}' isn't a valid timeframe — must be a positive number of seconds."
                }, status=400)

            # --- EXPIRY/ASSET VALIDATION ---
            # Checked once, right here at sync, instead of discovering it the
            # hard way on the first signal (PocketOption's own order library
            # rejects it mid-trade, wasting a signal and logging a confusing
            # Pydantic error instead of a clear reason).
            # Two separate floors:
            #   1. The order library's own Order model refuses any duration
            #      under 3s (patched 2026-12-12 — see models.py — to match
            #      PocketOption's real OTC floor; it used to hardcode 5s,
            #      independent of this engine's own check below).
            #   2. Real-market (non-OTC) pairs additionally require at least
            #      60s (1 minute) — PocketOption doesn't offer anything
            #      shorter for those on this account.
            is_otc_asset = "_otc" in target_asset.lower()
            if requested_duration < 3:
                return web.json_response({
                    "status": "error",
                    "message": f"Invalid EXP: {requested_duration}s is below the 3s floor PocketOption's "
                                f"order system enforces for every asset, OTC included."
                }, status=400)
            if not is_otc_asset and requested_duration < 60:
                return web.json_response({
                    "status": "error",
                    "message": f"Invalid EXP for {target_asset}: real-market pairs need at least 60s (1 min). "
                                f"You set {requested_duration}s — this only works on OTC assets."
                }, status=400)

            status_log.info("Bot active")
            state.update({
                "active_asset": target_asset,
                "base_amount": round(float(data.get('base_amount', 1.0)), 3),
                "multipliers": data.get('multipliers', [1.0] * 10),
                "chart_tf": requested_tf,
                "duration": requested_duration,  # Trade length: the EXP (S) box (falls back to the chart timeframe if absent/invalid)
                "daily_goal": float(data.get('daily_goal', 50.0)),
                "min_payout": new_min, 
                "funds_to_risk": float(data.get('funds_to_risk', 400.0)),
                "ssid": data.get('ssid'),
                "is_running": True,
                "is_paused": False,
                "manual_pause": False,
                "ever_connected": False,  # Fresh session — "AWAITING SYNC..." is accurate again
                                           # until the first real connection comes up.
                "sync_failed": False,  # Cleared on every fresh SYNC attempt; set True below if
                                        # connect_fresh_client() can't reach PocketOption at all,
                                        # so the panel can show "SYNC FAILED" instead of silently
                                        # looking identical to "haven't synced yet".
                "current_step": 0,
                "payout": 100,  # Let payout_monitor() take over immediately after WebSocket connects
                "alerts": []
            })
            state["current_stake"] = state["base_amount"]
            state["daily_profit"] = 0.0 
            state["last_bar_time"] = 0 
            # Wipe bar tracking on every fresh SYNC. Without this, a
            # same-asset restart shortly after a STOP left old, stale bars
            # in place, so the very first fresh tick could be evaluated
            # against bars that have nothing to do with the new session.
            state["bar_tracker"] = {}
            state["last_processed_bar"] = {}

            # --- RESTART RECOVERY ---
            # If the previous run died with a trade in flight (pending_trade.json
            # still exists), put the ladder position back where it was and look
            # the trade's result up on the page, instead of silently starting over
            # at Step 0. The strategy loop is held (is_trading) until that's done.
            if state.get("reconciling") and state.get("recover_snapshot"):
                # A second SYNC arrived mid-recovery — keep the restored position.
                snap = state["recover_snapshot"]
                state["current_step"] = snap["step"]
                state["daily_profit"] = snap["daily_profit"]
                state["consecutive_losses"] = snap["consecutive_losses"]
            elif state.get("pending_trade") is None:
                cand = load_pending_trade()
                if cand:
                    age = time.time() - float(cand.get("placed_at", 0))
                    if age <= PENDING_MAX_AGE_SEC:
                        state["current_step"] = int(cand.get("step", 0))
                        state["daily_profit"] = float(cand.get("daily_profit", 0.0))
                        state["consecutive_losses"] = int(cand.get("consecutive_losses", 0))
                        state["recover_snapshot"] = {
                            "step": state["current_step"],
                            "daily_profit": state["daily_profit"],
                            "consecutive_losses": state["consecutive_losses"],
                        }
                        state["reconciling"] = True
                        state["is_trading"] = True   # hold the strategy loop
                        asyncio.create_task(run_startup_recovery(cand))
                    else:
                        logging.info("🗑️ Discarding an old unfinished-trade record (too old to trust).")
                        clear_pending_trade()

            async def start_session():
                try:
                    detected_is_demo = detect_demo_from_ssid(state["ssid"])
                    state["is_demo"] = detected_is_demo
                    logging.info(
                        f"🔎 SSID MODE DETECTED: {'DEMO' if detected_is_demo else 'LIVE'} "
                        f"(read directly from pasted SSID, not assumed)"
                    )

                    # Same lock the reconnect monitor uses, so SYNC and an automatic
                    # reconnect can never build connections at the same time. The old
                    # client is torn down completely first (every leftover background
                    # task, not just the newest) so it can't keep fighting this one.
                    async with get_connect_lock():
                        await teardown_client(state.get("client"))
                        client = await connect_fresh_client()
                        if client is None:
                            logging.error("❌ SYNC could not connect. The connection monitor will keep trying in the background.")
                            state["sync_failed"] = True
                            status_log.info("Sync failed")
                            return
                        state["client"] = client
                        state["last_stream_time"] = time.time()
                        state["sync_failed"] = False
                    stream_ok = False
                    try:
                        await state["client"].subscribe_symbol_stream(
                            state["active_asset"], state["chart_tf"], on_live_tick
                        )
                        stream_ok = True
                    except Exception as e:
                        logging.error(f"⚠️ Stream subscription failed: {e}")

                    # Only report success when the price stream actually came up —
                    # a caught subscribe failure above used to fall straight through
                    # to these same two "success" lines regardless. The background
                    # connection_monitor() will still notice a dead/stalled stream
                    # on its own 40s check and trigger a real reconnect either way;
                    # this just keeps the status line honest about what happened here.
                    if stream_ok:
                        logging.info(f"✅ SYNC COMPLETE: Asset={state['active_asset']} | Payout={state['payout']}%")
                        status_log.info("Connection successful")
                    else:
                        logging.error(f"❌ SYNC: connected to PocketOption, but could not subscribe to {state['active_asset']}'s price stream. No live ticks will arrive until this recovers.")
                        status_log.info("Connection lost")
                except Exception as e:
                    logging.error(f"❌ Background Connection Error: {e}")

            asyncio.create_task(start_session())
            return web.json_response({"status": "ok"})

        # --- 2. MANUAL TRADE ACTION ---
        if action == 'TRADE':
            user_asset = data.get("asset", state["active_asset"])
            direction = data.get("direction") 
            amount = float(data.get("amount", state["current_stake"]))
            
            # FIXED: Encapsulated into a protected task container to prevent overlapping automated trades
            async def manual_trade_worker():
                state["is_trading"] = True
                # Set the shared cooldown timer BEFORE firing, same as the
                # automated loop does. Without this, the automated loop had
                # no way to know a trade just went out manually, and could
                # fire its own trade on top of this one within the same
                # martingale window.
                state["last_trade_time"] = asyncio.get_event_loop().time()
                placed = None
                try:
                    placed = await place_new_order(user_asset, amount, direction)
                finally:
                    # Same rule as the automated loop: a tracked trade keeps the
                    # lock until its watchdog releases it.
                    if placed != "TRACKING":
                        state["is_trading"] = False
                    
            asyncio.create_task(manual_trade_worker())
            return web.json_response({"status": "ok"})

        # --- 3. STATUS POLLING ACTION ---
        if action == 'STATUS':
            ui_asset = data.get('asset')
            if ui_asset:
                state["active_asset"] = format_asset(ui_asset)

            # The content script sends its OWN final payout decision here —
            # the result of comparing scraped-vs-websocket with the
            # chart-match rule already applied on its end. We store it
            # separately (not into state["payout"]) because the content
            # script's own next comparison depends on reading back the pure
            # websocket value via state["payout"] — overwriting it here
            # would create a feedback loop. payout_monitor() is what
            # actually decides whether to trust this value or fall back.
            final_payout = safe_int(data.get('final_payout'), 0)
            if final_payout > 0:
                state["content_payout"] = final_payout
                state["content_payout_time"] = time.time()

            if 'min_payout' in data:
                state["min_payout"] = safe_int(data.get('min_payout'), 90)

            target_min = state.get("min_payout", 90)
            
            # THE CONNECTION & SYNC FLAG
            is_successfully_synced = False
            if state.get("client") and state["client"].is_connected:
                is_successfully_synced = True
                state["ever_connected"] = True  # Once true for this session, stays true until
                                                 # the next SYNC — lets the UI tell a genuine
                                                 # network drop apart from not-yet-synced.
                # --- SINGLE SOURCE OF TRUTH INJECTION ---
                # Payout lookup code block has been cleanly stripped out of here.
                # This worker reads straight from the global state tracking memory map
                # populated continuously by your asynchronous payout_monitor loop.
                pass
            else:
                # Fallback to zero out memory parameters when the socket connection drops off entirely
                state["payout"] = 0

            # REMOVED: Auto-pause/resume logic here was conflicting with payout_monitor()
            # payout_monitor() is the single source of truth for pause/resume decisions

            current_alerts = list(state.get("alerts", []))
            if 0 < state["payout"] < target_min:
                msg = f"⚠️ LOW PAYOUT: {state['payout']}%"
                if msg not in current_alerts:
                    current_alerts.append(msg)
                    state["alerts"] = current_alerts
            else:
                state["alerts"] = [a for a in current_alerts if "LOW PAYOUT" not in a]

            return web.json_response({
                "status": "ok", 
                "daily_profit": state["daily_profit"],
                "daily_goal": state.get("daily_goal", 50.0),
                "current_stake": float(state.get("current_stake", 0)),
                "current_step": state.get("current_step", 0),
                "is_running": state["is_running"],
                "is_connected": is_successfully_synced, # UI turns green based on this
                "ever_connected": state.get("ever_connected", False),  # Tells the content script
                                                                        # whether a lost connection
                                                                        # right now is a genuine
                                                                        # network drop (True) or
                                                                        # just not-yet-synced (False)
                "sync_failed": state.get("sync_failed", False),  # True when SYNC (or a background
                                                                   # reconnect) genuinely tried and
                                                                   # failed to reach PocketOption at
                                                                   # all, so the panel can show that
                                                                   # instead of looking identical to
                                                                   # "haven't synced yet"
                "is_paused": state.get("is_paused", False),
                "manual_pause": state.get("manual_pause", False),  # So the content script knows not to bother proposing an auto-switch
                "is_demo": state.get("is_demo", True),  # Confirmed live vs. demo websocket payout stays consistent; content script skips page-scraping on live
                "payout": state.get("payout", 0),  # Instantly streams the single source of truth
                "scraped_payout": 0, # Kept structural key placeholder intact for UI payload parity
                "min_payout": state["min_payout"],
                "alerts": state["alerts"],
                "trial_expired": state.get("_trial_expired", False),  # Tells the content script
                                                                       # whether to show/hide the
                                                                       # "Extend Trial" link — only
                                                                       # relevant to Joe's build.
                "reconcile": state.get("reconcile_request"),  # content script reads this to look a trade's result up on the page
                "last_trade": {"asset": state["active_asset"]}
            })

        # --- 3b. MANUAL ASSET SWITCH (mid-martingale, no reset) ---
        # Lets the user swap the active asset while the bot is paused
        # (e.g. waiting out a low-payout window) without touching
        # current_step, current_stake, daily_profit, or consecutive_losses.
        # Those fields are asset-agnostic already, so a switch here is a
        # pure re-target: strategy_loop() will unsubscribe the old symbol
        # and subscribe the new one on its own the next time it runs
        # (it compares state["active_asset"] against last_requested_asset),
        # then continue the martingale sequence exactly where it left off.
        if action == 'SWITCH_ASSET':
            if not state.get("is_paused"):
                return web.json_response({
                    "status": "error",
                    "message": "Pause the bot before switching assets."
                }, status=400)

            new_asset_raw = data.get("asset")
            if not new_asset_raw:
                return web.json_response({
                    "status": "error",
                    "message": "No asset provided."
                }, status=400)

            new_asset = format_asset(new_asset_raw)
            old_asset = state.get("active_asset")

            # Reject anything that isn't a real, tradeable PocketOption
            # asset — reusing the exact same canonical list client.py
            # itself trusts before subscribing or placing an order, so
            # this can't drift out of sync with what's actually valid.
            # A typo here would previously sail through silently and only
            # fail later, quietly, when the engine tried to subscribe.
            if new_asset not in ASSETS and not ensure_asset_accepted(new_asset):
                return web.json_response({
                    "status": "error",
                    "message": f"'{new_asset_raw}' is not a recognized asset. Check the spelling and try again."
                }, status=400)

            if new_asset == old_asset:
                return web.json_response({"status": "ok", "active_asset": new_asset, "message": "Already active."})

            state["active_asset"] = new_asset
            # Force a fresh bar tracker for the new symbol rather than
            # reusing stale bars left over from a previous session on it.
            state.get("bar_tracker", {}).pop(new_asset, None)
            state.get("last_processed_bar", {}).pop(new_asset, None)
            state["last_bar_time"] = 0

            logging.info(
                f"🔀 MANUAL ASSET SWITCH: {old_asset} → {new_asset} "
                f"(Step {state.get('current_step', 0)} preserved, "
                f"Stake ${state.get('current_stake', 0):.2f} preserved, "
                f"Profit ${state.get('daily_profit', 0):.2f} preserved)"
            )

            return web.json_response({
                "status": "ok",
                "active_asset": new_asset,
                "current_step": state.get("current_step", 0),
                "current_stake": state.get("current_stake", 0),
                "daily_profit": state.get("daily_profit", 0),
            })

        # --- 3b2. AUTO ASSET SWITCH (content script → engine) ---
        # The content script scrapes PocketOption's own asset-list panel for
        # every visible pair's live payout, restricted to whichever category
        # (OTC or non-OTC) the session was originally synced on, and proposes
        # the best one here whenever the bot is sitting auto-paused for low
        # payout. Same effect as a manual SWITCH_ASSET (step/stake/profit are
        # preserved, only the asset and its bar tracker change) plus it also
        # clears the pause automatically — but, like AUTO_RESUME, it never
        # overrides a genuine human PAUSE click (manual_pause).
        if action == 'AUTO_SWITCH_ASSET':
            if state.get("manual_pause", False):
                return web.json_response({"status": "ok", "message": "Manually paused — ignored."})
            if not state.get("is_paused", False):
                return web.json_response({"status": "ok", "message": "Not paused — nothing to do."})

            new_asset_raw = data.get("asset")
            if not new_asset_raw:
                return web.json_response({"status": "error", "message": "No asset provided."}, status=400)

            new_asset = format_asset(new_asset_raw)
            old_asset = state.get("active_asset")

            if new_asset not in ASSETS and not ensure_asset_accepted(new_asset):
                return web.json_response({
                    "status": "error",
                    "message": f"'{new_asset_raw}' is not a recognized asset."
                }, status=400)

            # Keep the OTC/non-OTC category pinned to what this session was
            # originally synced on — the content script is responsible for
            # only ever proposing same-category candidates, but this is
            # checked again here too rather than trusting that blindly.
            old_is_otc = "_otc" in str(old_asset).lower()
            new_is_otc = "_otc" in str(new_asset).lower()
            if old_is_otc != new_is_otc:
                return web.json_response({
                    "status": "error",
                    "message": "Category mismatch (OTC vs non-OTC) — refusing to auto-switch across categories."
                }, status=400)

            if new_asset != old_asset:
                state["active_asset"] = new_asset
                state.get("bar_tracker", {}).pop(new_asset, None)
                state.get("last_processed_bar", {}).pop(new_asset, None)
                state["last_bar_time"] = 0
                logging.info(
                    f"🔀 AUTO ASSET SWITCH: {old_asset} → {new_asset} (payout-driven) "
                    f"(Step {state.get('current_step', 0)} preserved, "
                    f"Stake ${state.get('current_stake', 0):.2f} preserved, "
                    f"Profit ${state.get('daily_profit', 0):.2f} preserved)"
                )
                status_log.info(f"Switched asset: {old_asset} -> {new_asset} (low payout)")

            state["is_paused"] = False
            status_log.info("Resumed: payout recovered")

            return web.json_response({
                "status": "ok",
                "active_asset": state["active_asset"],
                "current_step": state.get("current_step", 0),
                "current_stake": state.get("current_stake", 0),
                "daily_profit": state.get("daily_profit", 0),
            })

        # --- 3c. PAGE RESULT REPORT (content script → engine) ---
        if action == 'RECONCILE_RESULT':
            state["reconcile_result"] = {k: data.get(k) for k in
                ("request_id", "outcome", "returned", "net", "matches", "known_before")}
            return web.json_response({"status": "ok"})

        # --- 4. STANDARD ACTIONS ---
        if action == 'STOP':
            state["is_running"] = False
            return web.json_response({"status": "ok"})

        if action == 'EXTEND_TRIAL':
            # Lets Joe extend his own trial by typing a password shared with
            # him (Discord/WhatsApp/etc.) instead of needing an owner.key
            # file placed physically next to his exe — not practical on a
            # machine Dan doesn't have hands-on access to. See
            # grant_trial_extension() / EXTENSION_PASSWORD above.
            submitted = str(data.get('password', '')).strip().lower()
            if submitted != EXTENSION_PASSWORD:
                logging.warning("🔑 EXTEND_TRIAL: wrong password submitted.")
                return web.json_response({"status": "error", "message": "Wrong password."}, status=403)
            if grant_trial_extension():
                state["_trial_expired"] = False
                logging.info(f"🔑 TRIAL EXTENDED by {EXTENSION_HOURS}h via password.")
                return web.json_response({
                    "status": "ok",
                    "message": f"Trial extended by {EXTENSION_HOURS} hours. Click SYNC & START again to resume."
                })
            return web.json_response({
                "status": "error",
                "message": "Can't extend yet — sync at least once first, or the trial record is invalid."
            }, status=400)
            
        if action == 'RESET': 
            state.update({"current_step": 0, "daily_profit": 0.0})
            state["current_stake"] = state.get("base_amount", 1.0)
            return web.json_response({"status": "ok"})

        if action == 'PAUSE': 
            state["is_paused"] = True
            state["manual_pause"] = True  # Manual override — auto resume will not clear this
            logging.info(f"⏸️ MANUAL PAUSE: {state.get('active_asset', '?')}")
            status_log.info("Bot paused")
            return web.json_response({"status": "ok"})

        if action == 'AUTO_PAUSE':
            # Fired by the content script's own client-side low-payout
            # detection — NOT a real human click. Deliberately does not
            # touch manual_pause, so AUTO_RESUME can still clear this once
            # payout genuinely recovers. Previously this shared the 'PAUSE'
            # action with real manual clicks, which incorrectly set
            # manual_pause=True and left the bot stuck until someone
            # manually hit Resume, even after payout was fine again.
            was_paused = state.get("is_paused", False)
            state["is_paused"] = True
            if not was_paused:
                logging.warning(f"⏸️ AUTO-PAUSED (content script): {state.get('active_asset', '?')}")
            return web.json_response({"status": "ok"})
        
        if action == 'RESUME':
            # Manual RESUME — always works regardless of manual_pause flag
            state["is_paused"] = False
            state["manual_pause"] = False
            logging.info(f"▶️ MANUAL RESUME: {state.get('active_asset', '?')}")
            status_log.info("Bot active")
            return web.json_response({"status": "ok"})

        if action == 'AUTO_RESUME':
            # Auto RESUME from payout recovery — only works if not manually paused
            if not state.get("manual_pause", False):
                if state.get("is_paused"):
                    logging.info(f"▶️ AUTO-RESUME: {state.get('active_asset', '?')} payout recovered and stable")
                    status_log.info("Resumed: payout recovered")
                state["is_paused"] = False
            return web.json_response({"status": "ok"})

        if action == 'TOGGLE_PAUSE': 
            state["is_paused"] = not state["is_paused"]
            state["manual_pause"] = state["is_paused"]  # Sync manual_pause with toggled state
            logging.info(f"{'⏸️ MANUAL PAUSE' if state['is_paused'] else '▶️ MANUAL RESUME'} (toggle): {state.get('active_asset', '?')}")
            status_log.info("Bot paused" if state["is_paused"] else "Bot active")
            return web.json_response({"status": "ok"})

        return web.json_response({"status": "unknown"})

    except Exception as e:
        logging.error(f"❌ Backend Request Error: {e}")
        return web.json_response({"status": "error", "message": str(e)}, status=500)

# ==============================================================================
# LOCAL-ONLY NETWORK LOCK — this engine must never be reachable from another
# machine. 127.0.0.1 ("localhost") never leaves the computer it runs on, so
# this is the ONLY host it is ever allowed to bind to, permanently.
#
# This is a hard-coded guarantee, not a setting: it exists so that no future
# edit, bad copy-paste, or someone else "helping" with the code could ever
# accidentally change this to 0.0.0.0 (all interfaces) or a real IP and open
# the control server up to the network without the change being impossible
# to miss — the engine simply refuses to start instead of silently exposing
# itself.
# ==============================================================================
LOCAL_ONLY_HOST = "127.0.0.1"
ENGINE_PORT = 5005

def _enforce_local_only_bind(host: str) -> str:
    if host != "127.0.0.1":
        # Deliberately fatal: a server that's supposed to be private has no
        # safe way to "fall back" — refusing to start is the only correct move.
        raise RuntimeError(
            f"🔒 REFUSING TO START: this engine is only ever allowed to bind "
            f"to 127.0.0.1 (this machine only). Got '{host}' instead, which "
            f"would make it reachable from other devices. This is not "
            f"configurable — fix the code, don't change this value."
        )
    return host

async def main():
    app = web.Application()
    cors = aiohttp_cors.setup(app, defaults={"*": aiohttp_cors.ResourceOptions(allow_credentials=True, expose_headers="*", allow_headers="*")})
    cors.add(app.router.add_post('/control', handle_request))
    asyncio.create_task(strategy_loop())
    asyncio.create_task(connection_monitor())
    asyncio.create_task(payout_monitor())
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    bind_host = _enforce_local_only_bind(LOCAL_ONLY_HOST)
    await web.TCPSite(runner, bind_host, ENGINE_PORT).start()

    # FIXED: Replaced raw print with structured logging to keep text logs perfectly aligned
    logging.info(f"🚀 Engine ONLINE on Port {ENGINE_PORT} (127.0.0.1 only — not reachable from other devices)")
    await asyncio.Event().wait()

if __name__ == "__main__":
    try: 
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit): 
        sys.exit(0)
