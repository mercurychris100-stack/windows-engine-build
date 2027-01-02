import asyncio
import sys
import os
import json
import logging
import statistics
import math
import csv
import uuid
import socket
import shutil
import subprocess
import sqlite3
import tempfile
import threading
from collections import deque
import pandas as pd
import numpy as np
import re
import datetime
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
    "reconnected_at": 0,           # time.time() of the last reconnect — see RECONNECT_COOLDOWN_SEC
                                   # in place_new_order(). 0 means "never" (or a first-ever SYNC),
                                   # which is already far enough in the past to never hold anything up.
    "cached_balance": None,        # Kept fresh by balance_refresher() — see BALANCE_CACHE_MAX_AGE_SEC
    "cached_balance_time": 0,      # and place_new_order(), which reads this instead of its own live fetch.
    "multipliers": [1.0] * 21,    # Updated to 21 slots to match the 20-box scrollable UI grid
                                   # plus Step 0 (2026-12-29: was 11, before that 10)
    "base_amount": 1.0, 
    "current_stake": 1.0,
    "current_step": 0,
    "trade_cycle_id": 0,           # Bumped every time the ladder resets back to Step 0
                                   # (win, fresh SYNC, manual RESET) — see log_activity()/
                                   # build_ticker_entries(): keeps the ticker's trade history
                                   # scoped to just the CURRENT cycle, not past ones too.
    "order_error": None,           # last order refusal reported by PocketOption (see on_order_refusal)
    "refusals_in_row": 0,
    "last_refusal": None,         # {time, code, hint, count, asset} — shown on the panel from the 1st refusal, not just the 3rd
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
    "activity_log": [],           # Rolling live-decision history — see log_activity() below

    # --- SMART STAKE --- (off by default; see the SMART STAKE block further
    # down for the full mechanics). "enabled" is set by the toggle at SYNC;
    # "affirmed" only becomes True once the questionnaire's Affirm button
    # has actually locked in valid numbers — a bot can be "enabled" but not
    # yet "affirmed" right after a fresh SYNC with the toggle on.
    "smart_stake_enabled": False,
    "smart_stake_affirmed": False,
    "smart_stake_levels": 0,
    "smart_stake_mode": None,          # "FIXED" or "LIVE"
    "smart_stake_profit_mode": None,   # "A" or "B" — LIVE only
    "smart_stake_locked_base": None,
    "smart_stake_locked_funds": None,
    "smart_stake_locked_min_payout": None,
    "smart_stake_offsets": [],         # permanent (Fixed/Option A) or dynamic (Option B) trim, per step
    "smart_stake_stakes": [],          # last-computed $ stake per step, for the read-only multiplier readout
    "smart_stake_cycle_loss": 0.0,     # actual money lost so far THIS cycle — Live Ladder's real prior_loss
    "smart_stake_trimmed_steps": [],   # which steps (1-indexed) got trimmed at Affirm — for the panel
    "smart_stake_worst_case_total": 0.0,  # total $ if every level lost, under the locked worst case

    "payout": 0,                  # Block trading until WebSocket delivers real payout data
    "payout_history": {},         # Per-asset deque of (time, payout) — see payout_monitor()
                                   # and get_payout_trend(). Shadow-logged only (signal_log.csv's
                                   # payout_now/payout_trend_30s columns), never gates a trade.
    "min_payout": 90,
    "mood_probe_lines": 0,         # EXPERIMENTAL (2026-12-23) — see _log_mood_probe() /
    "mood_probe_seen_types": set(),  # _on_unknown_event_mood_probe(). Pure observation, capped,
                                   # never read by anything that trades. Safe to remove later.
    "order_echo_lines": 0,          # EXPERIMENTAL (2026-12-24) — see _on_order_opened_echo_check().
    "order_echo_raw_logged": 0,     # Pure observation/comparison, capped, never gates a trade.
    "content_payout": None,       # Content script's own scraped-vs-websocket decision
    "content_payout_time": 0,     # When content_payout was last reported, for freshness checks
    "live_low_payout_since": 0,   # Live-only engine-side auto-switch: 0 = fine, timestamp = been
                                   # continuously paused for low payout since then (no DOM involved)
    "live_last_auto_switch_attempt": 0,  # Throttle for the live auto-switch scan below
    "known_bad_expiry": set(),    # (asset, duration) pairs that PocketOption has already
                                   # refused with IncorrectExpTime this session — added
                                   # 2026-12-29 so the bot stops retrying a combo it
                                   # already knows is impossible instead of burning
                                   # refusals_in_row on a deterministic failure. Cleared
                                   # on every fresh SYNC (duration can change there).
    "active_asset": "EURUSD_otc",
    "last_trade": {"asset": "EURUSD_otc", "status": "WAITING"},
    
    # =========================================================================
    # REAL-TIME INFRASTRUCTURE STORAGE INJECTIONS
    # =========================================================================
    "bar_tracker": {},            # Per-asset bar aggregation for the ONE active
                                   # timeframe (chart_tf) — see on_live_tick()
    "bar_tracker_htf": {},         # Per-asset bar aggregation for the higher,
                                   # confirmation-only timeframe — see
                                   # on_live_tick()/get_htf_bias(). Independent
                                   # of chart_tf's own bar_tracker above.
    "last_processed_bar": {},     # Per asset — the start-time of the last bar
                                   # this engine already evaluated, so a closed
                                   # bar is only ever checked once, not
                                   # re-checked on every loop tick
    "last_processed_bar_wick": {}, # ADDED (2026-12-30) — same purpose as
                                   # last_processed_bar above, but tracked
                                   # separately for wick_rejection's own turn
                                   # (see the 3-way turn rotation below), so
                                   # wick_rejection and the real strategy each
                                   # have their own independent "already acted
                                   # on this bar" memory and can't interfere
                                   # with each other across turn hand-offs.
    "last_processed_bar_vol": {},  # ADDED (2026-12-31) — same purpose, for
                                   # vol_squeeze's own turn (replaced
                                   # wick_rejection in the rotation, see
                                   # shadow_check_vol_squeeze_filtered()).

    # --- RECOVERY-TURN CONFIRMATION STATE (ADDED 2026-12-31, CHANGED
    # 2027-01-02) ---
    # tick_momentum's turn now behaves differently depending on how many
    # times it's already come up within the CURRENT recovery chain: the
    # FIRST time (per chain) it still fires directly off its latest shadow
    # read, same as always. Every time it comes back around again in that
    # same chain, it instead has to prove itself first — it fires silently
    # (a virtual trade, no money) first.
    #
    # CHANGED (2027-01-02): previously needed TM_CONFIRM_STREAK_NEEDED (2)
    # consecutive silent WINS before going live. Checked against 109 real
    # tick_momentum(+confirm) shadow trades in sequence (2027-01-02 batch):
    # winning did NOT predict winning again (45.1% after 1 prior win, 45.5%
    # after 2 — both BELOW the 51.0% baseline, and 22.2% after 3), while
    # LOSING did (57.4% after 1 prior loss, 60.0% after 2) — the opposite of
    # what the win-streak requirement assumed. So this now fires live the
    # turn immediately after a single silent LOSS, instead of after two
    # silent wins. Still sits out (retrying silently) for as long as its
    # silent reads keep winning, same "wait it out" shape as before — just
    # flipped which outcome it's waiting for. All dicts below are per-asset
    # and get cleared whenever a chain ends (a win resets the ladder) or the
    # active asset changes — see _reset_recovery_turn_state().
    "tm_chain_turn_count": {},  # Per asset — how many times tick_momentum's
                                # turn has gone live so far THIS chain. 0 =>
                                # next time is the direct-fire turn.
    "tm_confirm_last_loss": {}, # Per asset — True if the most recently
                                # RESOLVED silent confirmation trade came
                                # back a LOSS (the condition now required
                                # before the next turn fires live).
    "tm_confirm_pending": {},   # Per asset — True while a silent confirmation
                                # trade placed by this logic is still awaiting
                                # resolution, so a second one is never fired
                                # on top of it before the first resolves.
    "vol_squeeze_persist_count": {},  # Per asset — consecutive closed bars
                                # (regardless of whose turn it is) whose
                                # vol_regime_ratio has stayed under the
                                # squeeze threshold — see
                                # shadow_check_vol_squeeze_filtered(). This
                                # one is NOT chain-scoped, it tracks an
                                # ongoing market condition, so it's only
                                # cleared on asset switch, never on a win.

    # --- SHADOW STRATEGIES (added 2026-12-26) --- Three experimental entry
    # ideas (wick/rejection, intrabar tick momentum, volatility-squeeze
    # breakout) that run ALONGSIDE the real HA two-bar strategy purely to
    # collect real forward-test data. wick_rejection and vol_squeeze NEVER
    # call place_new_order(), never touch stake/balance/daily_profit, and
    # never affect the real trade's direction, timing, or outcome in any way.
    #
    # tick_momentum (added 2026-12-27) and wick_rejection (added 2026-12-30)
    # are the two exceptions, per forward-test data showing both tend to
    # outperform the real strategy specifically in the steps right after a
    # loss — wick_rejection was the best-performing shadow strategy overall
    # and specifically in the window right after a main-strategy loss, so it
    # was folded into live rotation the same way tick_momentum already was.
    # Steps 0 and 1 of a recovery cycle are always the real HA two-bar
    # strategy, same as before. From step 2 onward (two losses deep this
    # cycle), the real strategy, tick_momentum, and wick_rejection take TURNS,
    # one step each, in a 3-way rotation instead of both being eligible every
    # step: tick_momentum on step 2, wick_rejection on step 3, the real
    # strategy on step 4, tick_momentum on step 5, and so on — by
    # (step - 2) % 3. Whichever one isn't "on" for a given step is skipped
    # entirely that step, even if it also has a signal — see the turn-based
    # hand-off in the main trading loop. Steps 0-1 are completely unaffected —
    # only the real HA two-bar signal ever fires there.
    #
    # Each virtual trade is resolved purely from this engine's own live price
    # feed (the same ticks on_live_tick already processes) — never read from
    # PocketOption's order result/page, since there's no real order to look
    # up. See shadow_check_wick_rejection(), shadow_check_vol_squeeze(), the
    # tick-momentum check in on_live_tick(), and log_shadow_trade_csv().
    "shadow_trades": [],                # Pending virtual trades awaiting resolution.
    "shadow_tick_momentum_fired": {},   # Per asset — bar start-time the tick-momentum
                                         # shadow strategy already fired on this bar,
                                         # so it only ever fires once per forming bar.
    "shadow_tick_momentum_last": {},    # Per asset — {"direction", "wall_time", "used"}
                                         # for the most recent tick-momentum shadow
                                         # signal. Read (and marked "used") only on
                                         # tick_momentum's own turn, per the turn-based
                                         # hand-off described above.

    # ADDED (2027-01-01) — session-pattern tick logging (see
    # _session_pattern_update()). Per asset: a rolling deque of (tick_time,
    # price) covering the last SESSION_PATTERN_BUFFER_SECONDS, and the last
    # time a row was logged for that asset (for the once-per-second throttle).
    "session_tick_buffer": {},
    "session_pattern_last_log": {},
    # ADDED (2027-01-01, diagnostics pass) — per-asset/per-window rolling
    # history of range_Ws values, used the same way VOL_HISTORY_LEN/
    # range_history is used for bar0_vol_regime_ratio: each window's
    # vol_regime_ratio_Ws compares THIS row's range to the average of the
    # prior rows' ranges for that same window length, before this row's own
    # range gets folded in for next time.
    "session_pattern_range_history": {},
    # Tick-level analog of get_ha_streak()'s streak_len/streak_dir, but
    # built from consecutive LOGGED ROWS' 1-second net_move sign instead of
    # consecutive closed bars (session-pattern logging has no bar
    # boundaries to count) — {"dir": "call"/"put"/"flat", "len": int}.
    "session_pattern_streak": {},

    # --- SINGLE-TAB LOCK (added 2026-12-26) --- Every PocketOption tab/
    # profile/browser on this machine talks to this SAME local engine, so
    # this is the one place that can actually enforce "only one tab drives
    # the bot at a time." See handle_request()'s lock check, right after
    # it parses the incoming action.
    "active_tab_id": None,
    "active_tab_last_seen": 0,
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
    NOT the shell's current working directory. Still used elsewhere for
    general app-relative lookups, but no longer for trial.dat (see
    _trial_primary_dir below) — a bare folder-relative path meant the trial
    reset every time the exe/app was reinstalled or re-extracted to a new
    folder, which is exactly the hole this function's replacement closes."""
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


def _trial_primary_dir():
    """Where the visible trial.dat lives — a normal, stable, OS-standard
    per-user app-data folder, completely independent of wherever the exe/app
    binary itself happens to be installed or extracted. This is deliberately
    NOT _app_base_dir(): a trial.dat tied to the binary's own folder resets
    every time someone reinstalls, re-extracts to a new folder, or downloads
    a fresh copy — none of which should ever grant a new trial. It's also
    deliberately a different folder from _trial_shadow_path()'s hidden
    location, so finding and deleting one doesn't mean finding the other."""
    try:
        if sys.platform == 'win32':
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            d = os.path.join(base, "ZigZagSniper")
        elif sys.platform == 'darwin':
            d = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "ZigZagSniper")
        else:
            d = os.path.join(os.path.expanduser("~"), ".config", "ZigZagSniper")
        os.makedirs(d, exist_ok=True)
        return d
    except Exception as e:
        logging.debug(f"_trial_primary_dir failed, falling back to app folder: {e}")
        return _app_base_dir()  # last resort — old behavior, better than crashing


TRIAL_HOURS = 72
TRIAL_PATH = os.path.join(_trial_primary_dir(), "trial.dat")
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

# PocketOption's own hard floor/ceiling on any single stake — checked at SYNC
# (Base Stake) and at runtime (every computed ladder step), so a stake that
# would be refused by PocketOption itself is caught here first instead of
# wasting a signal on a guaranteed rejection.
MIN_STAKE = 1.0
MAX_STAKE = 20000.0

# ==============================================================================
# ACTIVITY LOG — rolling, timestamped, bounded list of notable live
# decisions (trade fired, win/loss, payout pause, etc). Distinct from
# state["alerts"] (one-time popups the content script shows and dismisses):
# this is the data pipeline for a future "ad board"-style moving ticker —
# the display design is deferred, but the mechanism (collecting + exposing
# the entries) is built now. Only meaningful while the bot is actively
# running and connected, since every call site below only fires in that
# context already.
# ==============================================================================
ACTIVITY_LOG_MAX = 50
# Backstop only — real staleness is now judged by category/asset relevance
# (see build_ticker_entries below), not by a blind clock. This just catches
# anything that somehow slips past that (very long idle gaps, edge cases),
# so nothing can sit on the ticker forever.
ACTIVITY_LOG_MAX_AGE_SEC = 1800  # 30 minutes

# Categories that represent a CURRENT STATUS rather than a one-off event —
# a newer entry in the same category always supersedes an older one, so only
# the latest of each is ever shown, regardless of how recent the older one
# still is. Categories not listed here ("trade", "refusal", "misc") are
# journal-style: many can be shown at once, newest first.
STATUS_CATEGORIES = {"pause_state", "connection", "smart_stake"}

def log_activity(msg, category="misc", asset=None, cycle=None):
    """Appends one short line to the rolling activity log, trimmed to the
    most recent ACTIVITY_LOG_MAX entries. Never raises — a logging-pipeline
    hiccup should never be able to take down a live trade.

    category/asset drive what actually stays ELIGIBLE to show on the ticker
    (see build_ticker_entries): a "status" category (is it paused? connected?
    affirmed?) only ever shows its single latest entry, and anything tagged
    with an asset disappears once that asset is no longer the one you're
    trading — instead of relying on a blind age cutoff to judge relevance.

    cycle (trade entries only) ties an entry to the martingale cycle it
    happened in (state["trade_cycle_id"], bumped on every win-reset back to
    Step 0, every fresh SYNC, and manual RESET) — see build_ticker_entries,
    which drops any "trade" entry from a cycle that isn't the current one.
    Without this, a finished cycle's "Step 1" trade could still be sitting
    in the ticker's rolling window right alongside the new cycle's own
    "Step 1" or "Step 3" trade, reading like a contradiction."""
    try:
        entry = {"time": time.time(), "msg": msg, "category": category, "asset": asset, "cycle": cycle}
        log = state.setdefault("activity_log", [])
        log.append(entry)
        if len(log) > ACTIVITY_LOG_MAX:
            del log[:len(log) - ACTIVITY_LOG_MAX]
    except Exception as e:
        logging.debug(f"log_activity failed (non-fatal): {e}")


def build_ticker_entries(full_log, active_asset, active_cycle=None):
    """Filters the full activity log down to what's still actually relevant
    right now, for the ticker display only (state["activity_log"] itself
    keeps the complete history untouched):
      - "trade" entries from a cycle other than active_cycle are dropped —
        only the CURRENT martingale cycle's own trades show, so a finished
        cycle's steps never sit alongside the new cycle's.
      - A "status" category (pause/connection/smart-stake) keeps only its
        single most recent entry — an older one is, by definition, superseded.
      - Anything tagged with an asset that no longer matches the asset you're
        currently trading is dropped — it was never about "right now" once
        you've moved on.
      - Everything else (trades, refusals, Friday warnings) is a journal:
        kept as a rolling list, most recent first.
      - A hard age cutoff (ACTIVITY_LOG_MAX_AGE_SEC) is applied on top of all
        of this as a backstop, not the primary mechanism.
    """
    now = time.time()
    fresh = [e for e in full_log if now - e.get("time", 0) <= ACTIVITY_LOG_MAX_AGE_SEC]

    latest_per_status_category = {}
    journal = []
    for e in fresh:
        cat = e.get("category", "misc")
        e_asset = e.get("asset")
        if e_asset and active_asset and e_asset != active_asset:
            continue  # about a pair you've since moved on from
        if cat == "trade" and active_cycle is not None and e.get("cycle") is not None and e.get("cycle") != active_cycle:
            continue  # a trade from a finished cycle — the new cycle has started fresh
        if cat in STATUS_CATEGORIES:
            # Keep overwriting — the last one wins, since we're iterating oldest-first.
            latest_per_status_category[cat] = e
        else:
            journal.append(e)

    # Status entries (pause/connection/smart-stake) go FIRST, most-recent
    # category change first — these are the "something needs to be told
    # right now" entries, so they lead the ticker text instead of waiting
    # in line behind older journal items. The journal follows, newest
    # first. The client displays this list in this same order, so a fresh
    # pause/disconnect is the very first thing that scrolls into view the
    # moment it happens, not something buried after a dozen older entries.
    status_entries = sorted(latest_per_status_category.values(), key=lambda e: e.get("time", 0), reverse=True)
    journal.sort(key=lambda e: e.get("time", 0), reverse=True)
    combined = status_entries + journal
    return combined


# ==============================================================================
# SMART STAKE
# ------------------------------------------------------------------------------
# Off by default. When affirmed (via the SMART_STAKE_AFFIRM action, after a
# normal SYNC), it takes over the stake calculation that would otherwise come
# from the plain multiplier chain — see the BRAIN CENTER block in
# strategy_loop(). Full spec recap:
#   - Step 0 is always exactly the user's own Base Stake, no formula.
#   - Steps 1..N use the "% of recovered loss" target schedule below:
#     stake = prior_loss * (1 + target_% / 100) / payout. Safe for any
#     positive payout, unlike a "% of stake" formula (which can divide by
#     zero/negative whenever payout <= target%).
#   - Fixed Ladder: every step uses the locked Minimum Payout as the
#     worst-case payout, for the WHOLE session — immune to asset switching
#     or payout drift, because it never depended on a live number anyway.
#   - Live Ladder: recalculates each step's stake AT THAT TRADE using
#     whatever real live payout exists then. Safe because real payout can
#     never fall below Minimum Payout (auto-switch prevents it), so a live-
#     calculated stake is always <= the worst-case ceiling already
#     validated at sync/reset.
#   - The worst-case ceiling (what's safe to spend) is set ONCE per cycle —
#     at sync (first time) and at every reset after a win (Option B only
#     re-assesses it there, never mid-cycle).
#   - Trim: if the standard schedule doesn't fit inside Funds to Risk under
#     the worst case, trim percentage points off each step (capped per
#     step), cumulatively and lazily (Step1 first, only touch Step2 if
#     Step1's cap alone isn't enough), using a precise numeric solve for the
#     smallest trim that fits — never just slapping on the full cap.
#   - Option A (strict): the sync-time trim is permanent for the whole
#     session, period — never loosens even if profit comes in.
#   - Option B (use profit, Live Ladder only): re-assessed at every reset
#     (never mid-cycle) in two phases — Phase 1 restores the original trim
#     back toward 0 (precise solve, step-ordered, mirroring the forward
#     trim); Phase 2 (only once fully restored) grants a flat +3-point
#     bonus progressively Step1->Step10, all-or-nothing per step. If
#     available budget later shrinks (should only happen if the whole
#     session is a net loss — the bot would be stopping anyway), the same
#     mechanism naturally walks any bonus/restoration back down first.
# ==============================================================================
# Two entirely separate curves now (2026-12-29), chosen by Levels, per Dan:
#
# Levels <= 11 (Steps 1-10): the ORIGINAL, untouched 130% -> ~38%-floor
# curve, with its original trim caps — exactly as it's always been. Never
# affected by anything below. Even fully trimmed this never gets close to
# break-even (margin only ever drops to ~36-117%), so it already satisfies
# "every step must profit" on its own, no extra floor logic needed.
#
# Levels > 11 (Steps 1-20, the whole ladder when a deep ladder is chosen):
# a separate, much gentler curve, built FRESH from Step 1 — NOT a
# continuation of the original curve. Continuing past the original curve's
# own Step 10 balance was tried first and found mathematically impossible
# to reconcile with Dan's "level 16 around $50-60k" target: by Step 10 the
# original curve already owes $18,246 (base $1, 90% payout), and full
# recovery alone forces roughly a 2.1x multiply per step regardless of
# margin, putting the floor from that baseline at ~$669k-$806k by level 16.
# Starting fresh instead gets MUCH closer: Joe's own $61,928 estimate
# (implied base ~$1, 15 steps, flat 2.1x multiplier every step) turns out,
# checked directly, to not actually fully recover past about Step 6 (short
# by $0.73 at Step 7, growing to short by $618.38 by Step 15) — so hitting
# his number on the nose would mean reproducing that same quiet shortfall.
# This curve is Joe's idea done properly instead: the SAME ~2.11x ratio
# falls out on its own from a flat, near-zero margin applied through the
# recovers-the-prior-loss formula (not a flat stake multiply), so it
# actually keeps the full-recovery promise at every single step. The
# result lands at $74,295 by level 16 — about 20% above Joe's figure, which
# is the closest possible while still genuinely never falling short.
# Already at SMART_STAKE_MIN_MARGIN_PCT (the hard floor every step's margin
# must stay above per Dan's own rule), so there's no room left to trim this
# curve further without breaking that rule — SMART_STAKE_TRIM_CAPS_SOFT is
# all zeros, meaning Levels > 11 can never be trimmed at all; if it doesn't
# fit Funds to Risk untrimmed, the Affirm handler's min-funds-needed message
# fires instead of silently shaving a step below the floor.
SMART_STAKE_STANDARD_PCT_ORIGINAL = [130.0, 64.29, 47.44, 41.62, 39.43, 38.60, 38.23, 38.09, 38.05, 38.02]
SMART_STAKE_TRIM_CAPS_ORIGINAL = [13.0, 8.0, 6.0, 3.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0]
SMART_STAKE_MIN_MARGIN_PCT = 0.1  # hard floor every step's margin must stay above, always
SMART_STAKE_STANDARD_PCT_SOFT = [SMART_STAKE_MIN_MARGIN_PCT] * 20
SMART_STAKE_TRIM_CAPS_SOFT = [0.0] * 20
SMART_STAKE_BONUS_CAP = 3.0
SMART_STAKE_MAX_LEVELS = 21  # was 11 — raised 2026-12-29 so Smart Stake can run the
                              # full 21-level ladder (Step 0 base stake + Steps 1-20),
                              # matching the extension's 20-box scrollable grid.
SMART_STAKE_MIN_LEVELS = 2


def smart_stake_curve_for_levels(levels):
    """Picks which pair of (standard %, trim caps) arrays applies, purely
    by how many Levels are chosen — see the big comment above. <=11 gets
    the original, untouched curve; >11 gets the separate, fresh-from-Step-1
    soft curve. Both arrays returned are always exactly 20 long (steps 1-20),
    padded with the soft/untrimmable tail values beyond whichever curve's
    own natural length (10 for original, 20 for soft) — so callers can
    always index up to levels-2 (the deepest possible step) without a
    bounds check."""
    if levels <= 11:
        pct = SMART_STAKE_STANDARD_PCT_ORIGINAL + SMART_STAKE_STANDARD_PCT_SOFT[10:]
        caps = SMART_STAKE_TRIM_CAPS_ORIGINAL + SMART_STAKE_TRIM_CAPS_SOFT[10:]
    else:
        pct = SMART_STAKE_STANDARD_PCT_SOFT
        caps = SMART_STAKE_TRIM_CAPS_SOFT
    return pct, caps


def smart_stake_worst_case(base, levels, pct_offsets, payout_pct):
    """Simulates the full ladder (Step 0 = base, Steps 1..levels-1 from the
    '% of recovered loss' formula) using a single payout_pct for every step
    — the worst-case assumption Fixed Ladder always uses, and the ceiling
    Live Ladder is validated against at sync/reset. Returns
    (stakes_list, total_if_every_step_loses)."""
    base = max(float(base), 0.01)
    standard_pct, _ = smart_stake_curve_for_levels(levels)
    stakes = [round(base, 2)]
    prior_loss = stakes[0]
    payout_frac = max(float(payout_pct), 1.0) / 100.0
    for step in range(1, levels):
        idx = step - 1
        pct = standard_pct[idx] + (pct_offsets[idx] if idx < len(pct_offsets) else 0.0)
        pct = max(pct, -99.0)  # guard against a nonsensical negative/zero multiplier
        stake = (prior_loss * (1.0 + pct / 100.0)) / payout_frac
        stake = round(stake, 2)
        stakes.append(stake)
        prior_loss += stake
    return stakes, prior_loss


def smart_stake_solve_trim(base, levels, min_payout, funds_to_risk):
    """Finds the minimal, cumulative, step-ordered trim that makes the
    worst-case ladder fit inside funds_to_risk, each step's reduction capped
    by SMART_STAKE_TRIM_CAPS. Uses bisection for a precise minimal trim at
    each step instead of just applying the full cap. Returns
    (offsets, fits) — offsets are <= 0 (points trimmed off), fits is False
    only when even every step's full cap still isn't enough."""
    n = levels - 1
    _, trim_caps = smart_stake_curve_for_levels(levels)
    offsets = [0.0] * n
    _, total = smart_stake_worst_case(base, levels, offsets, min_payout)
    if total <= funds_to_risk:
        return offsets, True

    for i in range(n):
        cap = trim_caps[i] if i < len(trim_caps) else 0.0
        test = list(offsets)
        test[i] = -cap
        _, total_at_cap = smart_stake_worst_case(base, levels, test, min_payout)
        if total_at_cap > funds_to_risk:
            offsets[i] = -cap  # even the full cap isn't enough alone — take it, move on
            continue
        lo, hi = 0.0, cap
        for _ in range(40):
            mid = (lo + hi) / 2.0
            test[i] = -mid
            _, total_mid = smart_stake_worst_case(base, levels, test, min_payout)
            if total_mid <= funds_to_risk:
                hi = mid
            else:
                lo = mid
        offsets[i] = -hi
        return offsets, True

    return offsets, False  # maxed out every cap and still doesn't fit


def smart_stake_recompute_offsets_for_reset(current_offsets, base, levels, min_payout, available_budget):
    """Option B only — called once per reset (a win), never mid-cycle.
    Phase 1 pays back the original trim, step by step in order, with the
    same precise bisection solve as the forward trim. Phase 2 (only once
    every offset is back to its full standard percentage) grants a flat
    +3-point bonus, progressively Step1->Step10, all-or-nothing per step.
    Also serves as the defensive reversal: if available_budget has shrunk
    since the offsets were last set, each step re-checks what it can
    actually afford, so a bonus or restoration that's no longer affordable
    gets walked back down the same way it was granted."""
    n = levels - 1
    offsets = list(current_offsets) if current_offsets else [0.0] * n
    if len(offsets) < n:
        offsets = offsets + [0.0] * (n - len(offsets))

    # --- DEFENSIVE REVERSAL FIRST ---
    # Only relevant if available_budget has actually shrunk below what the
    # CURRENT offsets need — which, per Dan, should only happen if the whole
    # session has gone to a net loss (a reset only ever follows a win, and
    # every win nets positive profit after recovering losses), in which case
    # the bot would be stopping on its own regardless. Kept purely as a
    # safety net, not expected to trigger in normal operation.
    _, total_now = smart_stake_worst_case(base, levels, offsets, min_payout)
    if total_now > available_budget:
        # Undo bonus first, step N back to step 1 (reverse of how it was
        # granted), stopping as soon as it fits again.
        for i in range(n - 1, -1, -1):
            if offsets[i] > 1e-9:
                offsets[i] = 0.0
                _, t = smart_stake_worst_case(base, levels, offsets, min_payout)
                if t <= available_budget:
                    return offsets
        # Still doesn't fit with every bonus stripped — re-trim from
        # scratch against the new (smaller) budget, using the same caps,
        # and never end up LESS trimmed than that fresh solve says is safe.
        fresh_offsets, _fits = smart_stake_solve_trim(base, levels, min_payout, available_budget)
        offsets = [min(a, b) for a, b in zip(offsets, fresh_offsets)]
        return offsets

    # --- PHASE 1: restore trim, in order ---
    for i in range(n):
        if offsets[i] < -1e-9:
            test = list(offsets)
            test[i] = 0.0
            _, total_full = smart_stake_worst_case(base, levels, test, min_payout)
            if total_full <= available_budget:
                offsets[i] = 0.0
                continue
            lo, hi = offsets[i], 0.0
            best = offsets[i]
            for _ in range(40):
                mid = (lo + hi) / 2.0
                test[i] = mid
                _, total_mid = smart_stake_worst_case(base, levels, test, min_payout)
                if total_mid <= available_budget:
                    best = mid
                    lo = mid
                else:
                    hi = mid
            offsets[i] = best
            return offsets  # still short here — stop, don't touch later steps this reset

    # --- PHASE 2: all-or-nothing +3 bonus, in order ---
    for i in range(n):
        if offsets[i] < SMART_STAKE_BONUS_CAP - 1e-9:
            test = list(offsets)
            test[i] = SMART_STAKE_BONUS_CAP
            _, total_bonus = smart_stake_worst_case(base, levels, test, min_payout)
            if total_bonus <= available_budget:
                offsets[i] = SMART_STAKE_BONUS_CAP
            else:
                break  # can't afford the full bonus here — stop, don't skip ahead

    return offsets


def smart_stake_on_reset_win():
    """Called from every path that resets current_step to 0 on a win (the
    live watchdog, page-reconciliation, and balance-fallback paths all
    reset the ladder position, so Option B's reassessment has to happen
    from all three, not just the live one). Resets the per-cycle real-loss
    tracker, and — Option B only — re-assesses the trim/bonus offsets
    against the fresh available budget before the next cycle starts."""
    global state
    state["smart_stake_cycle_loss"] = 0.0
    if not state.get("smart_stake_enabled") or not state.get("smart_stake_affirmed"):
        return
    if state.get("smart_stake_mode") != "LIVE" or state.get("smart_stake_profit_mode") != "B":
        return
    try:
        levels = state["smart_stake_levels"]
        base = state["smart_stake_locked_base"]
        min_payout = state["smart_stake_locked_min_payout"]
        available_budget = state.get("funds_to_risk", 0.0) + state.get("daily_profit", 0.0)
        new_offsets = smart_stake_recompute_offsets_for_reset(
            state.get("smart_stake_offsets", []), base, levels, min_payout, available_budget
        )
        state["smart_stake_offsets"] = new_offsets
        log_activity("Smart Stake: re-assessed trim/bonus at reset (Option B)", category="smart_stake")
    except Exception as e:
        logging.debug(f"smart_stake_on_reset_win failed (non-fatal): {e}")


def smart_stake_display_multipliers(levels, stakes):
    """Smart Stake's multiplier boxes are read-only, auto-filled with the
    RESULT of the calculation (stake[i] / stake[i-1]), never an input to
    it — there is no 'multiplier' input at all once Smart Stake is active.
    Pads out to 21 boxes (1.0 = inert) so the UI's 20-box scrollable layout
    (plus the implicit Step 0 base-stake slot) still has something sane in
    every slot. The last box is always inert by construction — N steps only
    ever have N-1 transitions between them. (Was padded to 11 before the
    2026-12-29 extension to 21 levels.)"""
    out = [1.0] * 21
    for i in range(1, min(levels, len(stakes))):
        prev = stakes[i - 1] if stakes[i - 1] else 1.0
        out[i - 1] = round(stakes[i] / prev, 4) if prev else 1.0
    return out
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
                       "trade_id": trade_id, "outcome": "DRAW", "net_profit": 0,
                       "post_entry_agree": _post_entry_agreement(
                           meta.get("asset"), meta.get("direction"),
                           meta.get("entry_time"), meta.get("raw_bar0_close"))})
    elif outcome == "WIN":
        returned = float(res.get("returned") or 0)
        if returned <= stake:
            returned = stake + float(res.get("net") or 0)
        net = returned - stake
        state["last_raw_payout"] = returned
        state["daily_profit"] += returned
        logging.info(f"💰 CONTRACT RESOLVED [WIN] | ID: {trade_id} | Net: +${net:.2f} {tag}")
        status_log.info("Trade won")
        log_activity(f"WIN on {meta.get('asset', state.get('active_asset'))} — net +${net:.2f}", category="trade", asset=meta.get('asset', state.get('active_asset')), cycle=state.get("trade_cycle_id", 0))
        _stat("wins")
        log_trade_csv({**meta, "timestamp": time.time(), "stake": stake,
                       "trade_id": trade_id, "outcome": "WIN", "net_profit": net,
                       "post_entry_agree": _post_entry_agreement(
                           meta.get("asset"), meta.get("direction"),
                           meta.get("entry_time"), meta.get("raw_bar0_close"))})
        state["current_step"] = 0
        state["consecutive_losses"] = 0
        state["trade_cycle_id"] = state.get("trade_cycle_id", 0) + 1
        smart_stake_on_reset_win()
        _reset_recovery_turn_state(asset_name or meta.get("asset") or state.get("active_asset"))
    else:  # LOSS
        state["current_step"] += 1
        state["consecutive_losses"] = state.get("consecutive_losses", 0) + 1
        state["smart_stake_cycle_loss"] = state.get("smart_stake_cycle_loss", 0.0) + stake
        logging.info(
            f"📉 CONTRACT RESOLVED [LOSS] | ID: {trade_id} | Net: -${stake:.2f} | "
            f"Now on Step {state['current_step']} | Streak: {state['consecutive_losses']} {tag}"
        )
        status_log.info("Trade lost")
        log_activity(f"LOSS on {meta.get('asset', state.get('active_asset'))} — now Step {state['current_step']} (streak {state['consecutive_losses']})", category="trade", asset=meta.get('asset', state.get('active_asset')), cycle=state.get("trade_cycle_id", 0))
        _stat("losses")
        log_trade_csv({**meta, "timestamp": time.time(), "stake": stake,
                       "trade_id": trade_id, "outcome": "LOSS", "net_profit": -stake,
                       "post_entry_agree": _post_entry_agreement(
                           meta.get("asset"), meta.get("direction"),
                           meta.get("entry_time"), meta.get("raw_bar0_close"))})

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


# --- EXPERIMENTAL TRADERS-MOOD PROBE (added 2026-12-23) ---
# Purely observational — does NOT parse, trust, or feed anything from this
# into trade_meta/signal_log.csv yet, let alone gate a trade. An old
# reference client (a different, "iqair"-style library this bot does NOT
# actually run on) subscribed to a "traders-mood-changed" push per asset —
# the real async library this bot uses has no built-in support for that
# event at all. This is a cheap, safe-by-construction way to find out
# whether PocketOption's live feed still sends anything like it, and in
# what shape, before building real parsing around an assumption:
#   1. _on_unknown_event_mood_probe() hooks the library's own existing
#      "unknown_event" hook (already emitted for any recognized JSON frame
#      whose event name isn't one of the ones the library explicitly
#      parses — no patching of the library's internals required for this
#      part, just listening to something it already produces).
#   2. The raw subscribe request is sent separately (see
#      resubscribe_active_asset()) using the client's own low-level
#      send_message(), mirroring the old reference client's request shape.
#      If the server ignores it, or answers in a shape that isn't even an
#      "unknown_event" (e.g. a raw frame type the library drops before
#      that point), we'll simply see nothing in the probe log — which is
#      itself the answer, and costs nothing to find out.
# Everything here is wrapped so a wrong assumption fails silently rather
# than ever reaching into the trading loop. Safe to delete this whole
# block later regardless of what the probe finds.
MOOD_PROBE_LOG_PATH = "traders_mood_probe.log"
MOOD_PROBE_MAX_LINES = 300   # hard cap — stops writing once reached, so a chatty/unexpected event can't run away


def _log_mood_probe(line):
    if state.get("mood_probe_lines", 0) >= MOOD_PROBE_MAX_LINES:
        return
    try:
        with open(MOOD_PROBE_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.utcnow().isoformat()}Z | {line}\n")
        state["mood_probe_lines"] = state.get("mood_probe_lines", 0) + 1
    except Exception:
        pass


def _on_unknown_event_mood_probe(data):
    """Registered on the library's existing "unknown_event" hook (see
    make_client()). Logs anything mood/trader-related in full, and logs
    every OTHER distinct unknown event type exactly once (not its full
    data, just the type name) — so if the real event name turns out to be
    something other than "traders-mood-changed", we'll still see it show
    up here instead of silently assuming it never arrived."""
    try:
        evt_type = str(data.get("type", ""))
        low = evt_type.lower()
        if "mood" in low or "trader" in low:
            _log_mood_probe(f"MOOD-LIKE EVENT: {data}")
            return
        seen = state.setdefault("mood_probe_seen_types", set())
        if evt_type not in seen:
            seen.add(evt_type)
            _log_mood_probe(f"(new unrecognized event type, logged once) {evt_type}")
    except Exception as e:
        logging.debug(f"mood probe handler failed: {e}")


# --- BROKER-STATED ASSET LINKAGE FOR SHADOW CORRELATION (added 2026-12-24) ---
# The client library already keeps a live per-asset info cache (refreshed
# continuously by the same payout feed payout_monitor() already polls),
# including a "linked_id" field — PocketOption's OWN stated link from one
# asset to another, for OTC synthetics too. This is a genuinely different,
# better-justified version of correlation than CORRELATION_PAIRS below: not
# us guessing a relationship between two symbols, but the broker stating
# one. We don't know whether that link implies a POSITIVE or NEGATIVE
# relationship though, so check_correlation_agreements() deliberately does
# NOT score it toward corr_overall_verdict — it only logs the raw same/
# opposite-direction match (see the "linked" branch there), so a future
# CSV can work out the sign empirically instead of us assuming one.
def get_broker_linked_companion(asset_name):
    """Resolves asset_name's own broker-stated linked_id back to a symbol,
    by reading the client's already-populated asset-info cache (no new
    subscription needed — this data arrives on the same payout feed we
    already watch). Returns None if the client isn't ready, this asset has
    no linked_id, or nothing in the cache matches it. Never raises."""
    client = state.get("client")
    if not client:
        return None
    try:
        info = client.get_asset_info(asset_name)
        linked_id = info.get("linked_id") if info else None
        if not linked_id:
            return None
        full = getattr(client, "_asset_info", {}) or {}
        for sym, other_info in full.items():
            if sym != asset_name and other_info.get("id") == linked_id:
                return sym
    except Exception as e:
        logging.debug(f"get_broker_linked_companion failed for {asset_name}: {e}")
    return None


# --- ASSET-INFO FIELDS: tradable / expirations / type (added 2026-12-24) ---
# Three more fields from that same already-populated asset-info cache,
# tested the same way as everything else today: logged alongside every
# signal first, not wired into any decision yet, so we can actually see
# whether they carry real information before trusting them with anything.
#   - tradable: the broker's own flag for "this asset can be traded right
#     now at all", separate from payout being low. We currently react only
#     to payout — if this ever reads false while we're mid-signal, that's
#     worth knowing regardless of what payout says.
#   - allowed expiries: the broker's own stated list of expiry durations
#     this asset accepts. We've hit IncorrectExpTime/IncorrectOpenTime
#     refusals before without a clean way to tell beforehand whether the
#     configured duration was even on the asset's own allowed list.
#     duration_allowed records whether it was, for this specific signal.
#   - type: the instrument-type category (turbo-option/binary-option/etc)
#     PocketOption itself files this asset under — mostly informational,
#     but it's the one thing that would confirm or contradict an assumption
#     the traders-mood probe is currently built on (that these assets are
#     all "turbo-option").
ASSET_TRADABILITY_DEBUG_CAP = 8  # one-off diagnostic, see note below — not a permanent log

def get_asset_tradability_info(asset_name):
    """Returns (tradable, allowed_expiries, instrument_type) read straight
    from the client's asset-info cache — no new subscription. Any piece
    that isn't available comes back as None rather than guessed.

    DIAGNOSTIC (added 2026-12-25): every logged trade so far came back with
    all four of these fields empty — 502/502 in the last test run. That's
    not "mostly missing", it's "never once worked", which points at either
    client.get_asset_info() returning nothing for this asset_name, or
    returning a dict whose keys aren't actually "tradable"/"expirations"/
    "type" on the real bundled client (built against a reference checkout
    of pocketoptionapi_async, not confirmed identical to what's in the real
    build — see the subscribe_symbol_stream note elsewhere). Rather than
    guess again, this logs the raw shape for the first few calls so the
    next bot_log.txt actually shows which of those it is. Capped, logs to
    the normal bot log (not a separate file) since this is only ever a
    handful of lines, then goes silent — it never gates or changes
    anything either way."""
    client = state.get("client")
    if not client:
        return None, None, None
    debug_n = state.get("_asset_tradability_debug_count", 0)
    try:
        info = client.get_asset_info(asset_name)
        if debug_n < ASSET_TRADABILITY_DEBUG_CAP:
            state["_asset_tradability_debug_count"] = debug_n + 1
            if not info:
                cache = getattr(client, "_asset_info", None)
                cache_keys = list(cache.keys())[:10] if isinstance(cache, dict) else "N/A (no _asset_info attr)"
                logging.info(
                    f"🔎 ASSET-INFO DEBUG: get_asset_info('{asset_name}') returned "
                    f"{info!r}. Cache has {len(cache) if isinstance(cache, dict) else '?'} "
                    f"entries, sample keys: {cache_keys}"
                )
            else:
                logging.info(f"🔎 ASSET-INFO DEBUG: get_asset_info('{asset_name}') returned keys={list(info.keys())}, raw={info!r}")
        if not info:
            return None, None, None
        return info.get("tradable"), info.get("expirations"), info.get("type")
    except Exception as e:
        if debug_n < ASSET_TRADABILITY_DEBUG_CAP:
            state["_asset_tradability_debug_count"] = debug_n + 1
            logging.info(f"🔎 ASSET-INFO DEBUG: get_asset_info('{asset_name}') raised {e!r}")
        logging.debug(f"get_asset_tradability_info failed for {asset_name}: {e}")
        return None, None, None


# --- ORDER-ECHO MISMATCH CHECK (added 2026-12-24) ---
# EXPERIMENTAL, logging-only — answers "did a commanded CALL ever actually
# open as a PUT (or the wrong asset)" with evidence instead of assumption,
# by comparing PocketOption's OWN echoed order confirmation (this event)
# against what we commanded, held in state["pending_trade"]. Never gates
# anything. We don't have a confirmed schema for this event's exact field
# names, so the first few are logged in full (RAW SAMPLE) to verify the
# guessed keys are right, separately from the mismatch check itself.
ORDER_ECHO_LOG_PATH = "order_echo_check.log"
ORDER_ECHO_MAX_LINES = 500


def _log_order_echo(line):
    if state.get("order_echo_lines", 0) >= ORDER_ECHO_MAX_LINES:
        return
    try:
        with open(ORDER_ECHO_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.utcnow().isoformat()}Z | {line}\n")
        state["order_echo_lines"] = state.get("order_echo_lines", 0) + 1
    except Exception:
        pass


def _on_order_opened_echo_check(data):
    try:
        if state.get("order_echo_raw_logged", 0) < 5:
            _log_order_echo(f"RAW SAMPLE (shape check, not yet a mismatch claim): {data}")
            state["order_echo_raw_logged"] = state.get("order_echo_raw_logged", 0) + 1

        pend = state.get("pending_trade")
        if not pend:
            return
        echoed_asset = data.get("asset")
        echoed_dir = data.get("action") or data.get("direction")
        if echoed_dir:
            echoed_dir = str(echoed_dir).lower()
        commanded_asset = pend.get("asset")
        commanded_dir = pend.get("direction")

        mismatches = []
        if echoed_asset and commanded_asset and echoed_asset != commanded_asset:
            mismatches.append(f"asset commanded={commanded_asset} echoed={echoed_asset}")
        if echoed_dir and commanded_dir and echoed_dir != str(commanded_dir).lower():
            mismatches.append(f"direction commanded={commanded_dir} echoed={echoed_dir}")

        if mismatches:
            _log_order_echo(f"MISMATCH on trade_id={pend.get('trade_id')}: {'; '.join(mismatches)}")
            logging.warning(
                f"⚠️ ORDER ECHO MISMATCH: {'; '.join(mismatches)} "
                f"(trade_id={pend.get('trade_id')}) — see order_echo_check.log"
            )
    except Exception as e:
        logging.debug(f"order echo check failed (non-fatal, experimental): {e}")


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
    try:
        client._websocket.add_event_handler("unknown_event", _on_unknown_event_mood_probe)
    except Exception as e:
        logging.debug(f"Could not hook traders-mood probe (non-fatal, experimental): {e}")
    try:
        client._websocket.add_event_handler("order_opened", _on_order_opened_echo_check)
    except Exception as e:
        logging.debug(f"Could not hook order-echo check (non-fatal, experimental): {e}")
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

    # --- EXPERIMENTAL TRADERS-MOOD PROBE (added 2026-12-23) ---
    # Best-effort, observation-only — see _on_unknown_event_mood_probe() /
    # traders_mood_probe.log above make_client(). Never raises into this
    # caller either way; if the server ignores it or answers in a shape
    # the library drops before it reaches us, we just see nothing logged.
    try:
        mood_frame = "42" + json.dumps([
            "subscribeMessage",
            {"name": "traders-mood-changed",
             "params": {"routingFilters": {"instrument": "turbo-option", "asset_id": active_asset}}}
        ], separators=(",", ":"))
        await client.send_message(mood_frame)
        logging.info(f"🧪 MOOD PROBE: sent experimental traders-mood subscribe for {active_asset} (observation only, see traders_mood_probe.log).")
    except Exception as e:
        logging.debug(f"mood probe subscribe failed (non-fatal, experimental): {e}")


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
        # Marks the moment the connection came back, so place_new_order()
        # can refuse to fire for a few seconds right after — a freshly
        # reconnected client can report is_connected=True before the
        # broker-side session is genuinely settled, which is the likeliest
        # explanation for an order that gets a local "success" (an ID back)
        # but never actually registers on PocketOption's own page.
        state["reconnected_at"] = time.time()
        logging.info("✅ Reconnected successfully.")
        status_log.info("Connection successful")
        log_activity(f"RECONNECTED on {state.get('active_asset', '?')}", category="connection")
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
                    log_activity(f"CONNECTION LOST on {state.get('active_asset', '?')} — reconnecting...", category="connection")
                    consecutive_down_ticks = 0
                    consecutive_dead_ticks = 0
                    await rebuild_connection()
        except Exception as e:
            logging.error(f"❌ Connection monitor encountered error: {str(e)}")

        await asyncio.sleep(CONNECTION_CHECK_SEC)


# ==============================================================================
# FRIDAY PRE-WEEKEND CLOSURE WARNING
# ------------------------------------------------------------------------------
# Scope (as agreed): every amateur already knows real pairs don't trade on
# weekends, so this never warns about the weekend closure itself. It only
# warns while a REAL (non-OTC) pair is actively being traded on a Friday,
# starting at the earlier/safer edge of the estimated close window — 19:00
# UTC (8pm Lagos time) — and repeats every 10 minutes from there until the
# pair actually goes unavailable (see the subscribe-failure hook in
# strategy_loop() above) or the bot stops trading. The 19:00/21:00 UTC
# window itself comes from a single real data point (Joe's log showing real
# pairs vanish around 10pm Nigerian time); the subscribe-failure hook keeps
# logging the real moment going forward so the window can be tightened with
# more Fridays' worth of data instead of staying a one-off guess.
# ==============================================================================
FRIDAY_WARNING_START_UTC_HOUR = 19   # 8pm Lagos (UTC+1) = 19:00 UTC
FRIDAY_WARNING_INTERVAL_SEC = 50 * 60

async def friday_closure_monitor():
    global state
    last_fired_block = None
    while True:
        try:
            now = datetime.datetime.utcnow()
            is_friday = (now.weekday() == 4)  # Monday=0 ... Friday=4
            asset = state.get("active_asset", "") or ""
            is_real_pair = "_otc" not in asset.lower()
            past_start = now.hour >= FRIDAY_WARNING_START_UTC_HOUR
            actively_trading = (
                state.get("is_running") and not state.get("is_paused")
                and state.get("client") is not None
                and getattr(state["client"], "is_connected", False)
            )

            if is_friday and past_start and is_real_pair and actively_trading:
                # One alert per 10-minute block, not one per 30s tick.
                minutes_since_start = (now.hour - FRIDAY_WARNING_START_UTC_HOUR) * 60 + now.minute
                block = minutes_since_start // (FRIDAY_WARNING_INTERVAL_SEC // 60)
                if block != last_fired_block:
                    last_fired_block = block
                    # 🚨 (not ⚠️) so this actually pops up/sounds on the content
                    # script — and the embedded timestamp makes every 10-minute
                    # firing a distinct string, so it isn't deduped away after
                    # the first one the way a static message would be.
                    msg = (f"🚨 FRIDAY CLOSE WARNING ({now.strftime('%H:%M')} UTC): {asset} is a real pair — "
                           f"it can be gone anytime soon as the weekend close approaches.")
                    state["alerts"].append(msg)
                    log_activity(msg, category="misc", asset=asset)
                    logging.warning(msg)
            else:
                last_fired_block = None
        except Exception as e:
            logging.debug(f"friday_closure_monitor tick failed (non-fatal): {e}")

        await asyncio.sleep(30)


LIVE_AUTO_SWITCH_WAIT_SECONDS = 10 * 60  # Same 10-minute grace period as the demo content script

BALANCE_CACHE_MAX_AGE_SEC = 2  # place_new_order() trusts the cache kept fresh by
                                # balance_refresher() below up to this age, and only
                                # falls back to its own live fetch if it's gone stale.


async def balance_refresher():
    """Keeps state['cached_balance']/['cached_balance_time'] fresh in the
    background (about once a second) purely so place_new_order() can read
    an already-recent balance instantly instead of doing its own live
    network round-trip right in the critical path between a signal firing
    and the order actually being sent. That round-trip was adding real,
    measurable delay (~1s, confirmed from a real log) between the signal
    and the order landing — enough to tip a short expiry into PocketOption's
    own IncorrectOpenTime rejection on an unlucky trade. The real-funds
    guardrail in place_new_order() still gets checked against a real
    balance every time, just one that's at most BALANCE_CACHE_MAX_AGE_SEC
    seconds old instead of always doing a fresh fetch in that exact moment."""
    global state
    while True:
        try:
            if state.get("is_running") and state.get("client") and state["client"].is_connected:
                account_info = await asyncio.wait_for(state["client"].get_balance(), timeout=3.0)
                if hasattr(account_info, 'balance'):
                    bal = float(account_info.balance)
                elif isinstance(account_info, dict):
                    bal = float(account_info.get("balance", 0) or account_info.get("data", {}).get("balance", 0))
                else:
                    bal = float(account_info)
                state["cached_balance"] = bal
                state["cached_balance_time"] = time.time()
        except Exception as e:
            logging.debug(f"balance_refresher failed (non-fatal): {e}")
        await asyncio.sleep(1.0)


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

                # Shadow payout-trend history — logging only, see
                # get_payout_trend(). min_payout pass/fail below still uses
                # effective_payout directly, exactly as before.
                if effective_payout and effective_payout > 0:
                    hist = state.setdefault("payout_history", {}).setdefault(
                        asset, deque(maxlen=PAYOUT_HISTORY_LEN)
                    )
                    hist.append((time.time(), effective_payout))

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
                            state.get("last_processed_bar_wick", {}).pop(best_asset, None)
                            state.get("last_processed_bar_vol", {}).pop(best_asset, None)
                            state.get("vol_squeeze_persist_count", {}).pop(best_asset, None)
                            _reset_recovery_turn_state(old_asset)
                            _reset_recovery_turn_state(best_asset)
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

# --- MULTI-TIMEFRAME CONFIRMATION + HEIKIN-ASHI (added 2026-12-22) ---
# The entry signal used to be a straight two-bar continuation on raw OHLC
# bars at the single trade timeframe — i.e. literal pattern-following, not
# prediction. Two changes, done together because they're both aimed at the
# same problem (raw bars are noisy, a single timeframe is easy to fake):
#   1. The continuation check now runs on Heikin-Ashi bars instead of raw
#      OHLC — HA bars are each partly an average of the one before them,
#      which smooths out the single-tick noise that made the old raw-bar
#      win rate come out close to a coin flip (measured: ~47.6% in
#      signal_log.csv). The tradeoff is a little lag, which is fine for a
#      continuation entry since it's trying to catch an already-moving
#      trend, not a reversal.
#   2. A second, higher timeframe is tracked purely for direction — the
#      lower-timeframe (trade) entry is only taken if this higher
#      timeframe's own latest closed HA bar agrees. This is the
#      "multi-timeframe confirmation" piece: don't take a short-timeframe
#      entry that's really just noise fighting the bigger trend.
# Both are logged into trade_meta (and from there into signal_log.csv) so
# this can actually be measured against real outcomes the same way the old
# raw-bar approach was — not just assumed to be better.
HTF_MULTIPLIER = 6     # higher timeframe = chart_tf * this ...
HTF_MIN_SECONDS = 30   # ... clamped to at least this many seconds ...
HTF_MAX_SECONDS = 600  # ... and at most this many.

# --- SHADOW "HIDDEN NUMBER" LEADING-INDICATOR LOGGING (added 2026-12-23) ---
# None of these gate a trade. They're logged alongside every signal in
# signal_log.csv purely so a future CSV pull has enough volume to tell
# whether any of them actually lead price, same discipline as HTF/
# correlation before them. Four things, picked because they're all
# genuinely NEW information (not another view of the same closed-bar
# pattern HA/HTF already use):
#   1. bar0_body_ratio / bar1_body_ratio — how decisively the signal bar(s)
#      closed (body as a fraction of the full high-low range). A follow-up
#      on the one real lead found in Joe's Dec 20 data: moderate-strength
#      closes (30-60% body) won noticeably more than very strong or very
#      weak ones in that sample (174 trades — too thin to act on alone).
#   2. bar0_tick_count / bar0_decel_ratio / bar0_reversal_count — intrabar
#      tick-level behavior of the bar that just closed, captured WHILE it
#      was still forming (not just its final OHLC). decel_ratio compares
#      the back half of the bar's move to the front half (same sign and
#      >=1 = still accelerating into the close; same sign and <1 = slowing
#      down; sign flip = it reversed before closing). reversal_count is a
#      whipsaw/choppiness count. See _compute_tick_stats().
#   3. payout_now / payout_trend_30s — PocketOption's own payout % reflects
#      its internal risk model for that asset; this tracks whether it's
#      been rising or falling over the last ~30s, not just its instant
#      value (which was already used, but only as a pass/fail threshold,
#      throwing the trend away). See get_payout_trend().
#   4. streak_len / streak_dir — how many consecutive closed HA bars (this
#      asset/timeframe) have gone the same direction, ending at bar0. Logs
#      the raw number so a future CSV pull can check per-asset whether
#      long streaks tend to continue or revert, instead of assuming every
#      asset behaves the same. See get_ha_streak().
#   5. bar0_vol_regime_ratio — the signal bar's own high-low range compared
#      to this asset/timeframe's recent average range (added 2026-12-23,
#      after the hour-of-day pull on the combined CSVs: some hours read a
#      lot stronger than others, e.g. 63-65% vs ~20-45%, but on too few
#      distinct calendar days per hour bucket to tell a real time-of-day
#      effect apart from one volatile session. This is a cheaper, asset-
#      local stand-in for "is this a volatile moment or a quiet one" that
#      doesn't need days of data to start meaning something, since it's
#      self-normalized per asset/timeframe. >1 = this bar's range was
#      wider than its own recent average (volatility expansion), <1 =
#      narrower (contraction). Shadow-logged only, same as the other four.
TICK_HISTORY_CAP = 300      # per-bar intrabar tick cap, so a slow/long bar can't grow this unbounded
STREAK_HISTORY_LEN = 20     # how many closed HA bars of direction history we keep per asset/tf
PAYOUT_HISTORY_LEN = 60     # ~3 minutes of payout readings at payout_monitor's 3s poll interval
PAYOUT_TREND_LOOKBACK_SEC = 30
VOL_HISTORY_LEN = 20        # how many closed raw bars' ranges we average for the volatility baseline


def _htf_seconds_for(tf):
    return max(HTF_MIN_SECONDS, min(HTF_MAX_SECONDS, tf * HTF_MULTIPLIER))


def _heikin_ashi_bar(prev_ha, raw_bar):
    """
    Converts one closed raw OHLC bar into its Heikin-Ashi equivalent, given
    the previous HA bar (or None for the very first bar after a reset).

        HA_close = (O + H + L + C) / 4
        HA_open  = (prev HA_open + prev HA_close) / 2   (or (O+C)/2 with no prior bar)
        HA_high  = max(H, HA_open, HA_close)
        HA_low   = min(L, HA_open, HA_close)
    """
    o, h, l, c = raw_bar["open"], raw_bar["high"], raw_bar["low"], raw_bar["close"]
    ha_close = (o + h + l + c) / 4.0
    ha_open = (o + c) / 2.0 if prev_ha is None else (prev_ha["open"] + prev_ha["close"]) / 2.0
    ha_high = max(h, ha_open, ha_close)
    ha_low = min(l, ha_open, ha_close)
    return {"start": raw_bar["start"], "open": ha_open, "high": ha_high, "low": ha_low, "close": ha_close}


def _compute_tick_stats(ticks):
    """
    Intrabar tick-level stats for one just-closed bar — captures HOW price
    got to its close, not just the close itself, from the raw tick stream
    that arrived while the bar was still forming. Pure shadow logging (see
    signal_log.csv's bar0_tick_count/bar0_decel_ratio/bar0_reversal_count),
    never used to gate a trade. Returns {} if there aren't enough ticks to
    say anything meaningful.
    """
    n = len(ticks)
    if n < 4:
        return {"tick_count": n, "decel_ratio": 0.0, "reversal_count": 0}

    mid = n // 2
    first_half_move = ticks[mid][1] - ticks[0][1]
    second_half_move = ticks[-1][1] - ticks[mid][1]
    # Same sign and >=1 => still accelerating into the close; same sign and
    # <1 => slowing down; opposite sign => it reversed before the bar closed.
    decel_ratio = round(second_half_move / first_half_move, 4) if first_half_move != 0 else 0.0

    reversal_count = 0
    last_dir = 0
    for i in range(1, n):
        d = ticks[i][1] - ticks[i - 1][1]
        if d == 0:
            continue
        cur_dir = 1 if d > 0 else -1
        if last_dir != 0 and cur_dir != last_dir:
            reversal_count += 1
        last_dir = cur_dir

    return {"tick_count": n, "decel_ratio": decel_ratio, "reversal_count": reversal_count}


def _advance_bar_tracker(tracker, tf, price, tick_time):
    """
    Shared bucket/close logic for one bar tracker dict — used for both the
    trade-timeframe tracker and the higher confirmation-timeframe tracker,
    so the two stay built the exact same way. Mutates `tracker` in place.
    Returns the just-closed raw bar, or None if no bar closed on this tick.

    Also maintains three shadow, logging-only pieces of history alongside
    the bars themselves (see the block above _htf_seconds_for's comment for
    why): each closed bar gets "tick_stats" and "vol_regime_ratio" attached
    (the latter from a rolling "range_history" of recent bar ranges), and
    each closed HA bar's direction is appended to a rolling
    "ha_dir_history" used by get_ha_streak(). None of this affects any
    trading decision — all three are read only at signal time, for logging.
    """
    if tracker.get("tf") != tf:
        tracker["tf"] = tf
        tracker["current"] = None
        tracker["closed"].clear()
        tracker["ha_closed"].clear()
        tracker["ha_prev"] = None
        tracker["current_ticks"] = []
        tracker["ha_dir_history"] = deque(maxlen=STREAK_HISTORY_LEN)
        tracker["range_history"] = deque(maxlen=VOL_HISTORY_LEN)

    bucket_start = int(tick_time // tf) * tf
    current = tracker["current"]
    closed_bar = None

    if current is None or current["start"] != bucket_start:
        if current is not None:
            current["tick_stats"] = _compute_tick_stats(tracker.get("current_ticks") or [])

            # Volatility-regime ratio — compared against bars BEFORE this
            # one (so it's not just comparing the bar to itself), then this
            # bar's own range gets folded into the history for the next one.
            range_hist = tracker.setdefault("range_history", deque(maxlen=VOL_HISTORY_LEN))
            bar_range = current["high"] - current["low"]
            avg_prior_range = (sum(range_hist) / len(range_hist)) if range_hist else None
            current["vol_regime_ratio"] = (
                round(bar_range / avg_prior_range, 4) if avg_prior_range and avg_prior_range > 0 else None
            )
            range_hist.append(bar_range)

            tracker["closed"].append(current)
            ha_bar = _heikin_ashi_bar(tracker.get("ha_prev"), current)
            tracker["ha_closed"].append(ha_bar)
            tracker["ha_prev"] = ha_bar
            closed_bar = current

            ha_dir = "call" if ha_bar["close"] > ha_bar["open"] else ("put" if ha_bar["close"] < ha_bar["open"] else "flat")
            tracker.setdefault("ha_dir_history", deque(maxlen=STREAK_HISTORY_LEN)).append(ha_dir)

        tracker["current"] = {"start": bucket_start, "open": price, "high": price, "low": price, "close": price}
        tracker["current_ticks"] = [(tick_time, price)]
    else:
        current["high"] = max(current["high"], price)
        current["low"] = min(current["low"], price)
        current["close"] = price
        ticks = tracker.setdefault("current_ticks", [])
        ticks.append((tick_time, price))
        if len(ticks) > TICK_HISTORY_CAP:
            del ticks[: len(ticks) - TICK_HISTORY_CAP]

    return closed_bar


def on_live_tick(data):
    """
    Persistent callback registered via client.subscribe_symbol_stream().

    Confirmed wire format from the library's _on_json_data dispatch is a flat
    dict per tick: {"asset": ..., "time": ..., "price": ...}.

    Builds TWO real OHLC bars from the incoming tick stream per asset: the
    trade timeframe (state["chart_tf"], as before) and a higher timeframe
    used only for trend confirmation (see HTF_MULTIPLIER above) — both also
    get their Heikin-Ashi equivalent computed the moment they close. Each
    asset keeps its own current (still-forming) bar and a short history of
    CLOSED bars, per tracker. A bar only ever gets added to that history
    once its time window has actually elapsed — nothing here is ever
    evaluated while still forming, which is what avoids the repainting
    problem discussed for ZigZag.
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

        # SESSION-PATTERN TICK LOGGING (added 2027-01-01, per Dan) — every
        # asset a tick arrives for, not just the one actively trading right
        # now, since the point is to build up a picture of each asset's own
        # session rhythm for whenever it might get traded. Pure logging, see
        # _session_pattern_update()'s own docstring.
        _session_pattern_update(asset_name, tick_time, price)

        tf = state.get("chart_tf", 5)
        htf = _htf_seconds_for(tf)

        tf_state = state["bar_tracker"].setdefault(
            asset_name, {"tf": tf, "current": None, "closed": deque(maxlen=3), "ha_closed": deque(maxlen=3), "ha_prev": None}
        )
        htf_state = state["bar_tracker_htf"].setdefault(
            asset_name, {"tf": htf, "current": None, "closed": deque(maxlen=3), "ha_closed": deque(maxlen=3), "ha_prev": None}
        )

        closed_bar = _advance_bar_tracker(tf_state, tf, price, tick_time)
        _advance_bar_tracker(htf_state, htf, price, tick_time)

        # BAD-STRETCH COMPOSITE (added 2027-01-02, per Dan) — logging only,
        # see the comment block above _bad_stretch_update() for what this
        # is and why it's not gating anything yet.
        if closed_bar:
            _bad_stretch_update(asset_name, closed_bar)

        # --- SHADOW STRATEGIES: resolve any virtual trades (any asset, any
        # strategy) whose expiry has passed, every single tick. Pure
        # observation — see _shadow_resolve_due(). ---
        if state.get("shadow_trades"):
            _shadow_resolve_due(asset_name, price, tick_time)

        # --- SHADOW STRATEGY #3 (tick momentum) --- judged INTRABAR, before
        # this bar even closes, only for the asset actually being traded
        # right now. Fires at most once per forming bar.
        if asset_name == state.get("active_asset"):
            current_ticks = tf_state.get("current_ticks") or []
            current_bar = tf_state.get("current")
            if current_bar is not None and len(current_ticks) >= SHADOW_TICK_MOMENTUM_MIN_TICKS:
                bar_start = current_bar["start"]
                if state["shadow_tick_momentum_fired"].get(asset_name) != bar_start:
                    stats = _compute_tick_stats(current_ticks)
                    if stats["reversal_count"] <= SHADOW_TICK_MOMENTUM_MAX_REVERSALS:
                        net_move = current_ticks[-1][1] - current_ticks[0][1]
                        tick_dir = "call" if net_move > 0 else ("put" if net_move < 0 else None)
                        if tick_dir:
                            state["shadow_tick_momentum_fired"][asset_name] = bar_start
                            _shadow_fire("tick_momentum", asset_name, tick_dir, price, tick_time,
                                         state.get("duration", tf))
                            # Also remember it as the most recent tick-momentum
                            # read for this asset, for the recovery-step
                            # fallback (current_step > 0) in the main trading
                            # loop below. "used" starts False — the fallback
                            # sets it True once it actually trades off this
                            # signal, so the same read is never reused for a
                            # second recovery trade.
                            state["shadow_tick_momentum_last"][asset_name] = {
                                "direction": tick_dir,
                                "wall_time": time.time(),
                                "used": False,
                            }

        if closed_bar is not None:
            # Continuous correlation watch — only for the asset actually
            # being traded right now (not its companions, which also flow
            # through this same callback), and only when it has configured
            # companions at all. See log_correlation_watch() for why this
            # logs every bar close instead of only at trade-signal moments.
            if asset_name == state.get("active_asset"):
                watch_companions = get_correlation_companions(asset_name)
                if watch_companions:
                    bar_bullish = closed_bar["close"] > closed_bar["open"]
                    bar_bearish = closed_bar["close"] < closed_bar["open"]
                    if bar_bullish or bar_bearish:  # skip perfectly flat bars
                        primary_direction = "call" if bar_bullish else "put"
                        watch_result = check_correlation_agreements(watch_companions, primary_direction)
                        log_correlation_watch({
                            "timestamp": tick_time,
                            "primary_asset": asset_name,
                            "bar_open": closed_bar["open"], "bar_high": closed_bar["high"],
                            "bar_low": closed_bar["low"], "bar_close": closed_bar["close"],
                            "primary_bar_direction": primary_direction,
                            **watch_result,
                        })

                # --- SHADOW STRATEGIES #2 (wick/rejection) and #4 (vol
                # squeeze) --- evaluated on every CLOSED bar for the active
                # asset only, independent of whether the real HA two-bar
                # signal fired this bar or not.
                shadow_duration = state.get("duration", tf)
                ha_closed = tf_state.get("ha_closed")
                if ha_closed:
                    wick_dir = shadow_check_wick_rejection(ha_closed[-1])
                    if wick_dir:
                        _shadow_fire("wick_rejection", asset_name, wick_dir, price, tick_time, shadow_duration)
                squeeze_dir = shadow_check_vol_squeeze(closed_bar)
                if squeeze_dir:
                    _shadow_fire("vol_squeeze", asset_name, squeeze_dir, price, tick_time, shadow_duration)

                # ADDED (2026-12-31) — persistence counter updated here, ONCE
                # per closed bar, regardless of whose turn it is right now;
                # see _vol_squeeze_update_persistence()'s own docstring for
                # why this is the one place that's allowed to happen. The
                # filtered variant is then logged separately for comparison
                # against the plain vol_squeeze above, same pattern used for
                # tick_momentum/wick_rejection before they went live.
                _vol_squeeze_update_persistence(asset_name, closed_bar)
                squeeze_filtered_dir = shadow_check_vol_squeeze_filtered(asset_name, closed_bar)
                if squeeze_filtered_dir:
                    _shadow_fire("vol_squeeze_filtered", asset_name, squeeze_filtered_dir, price, tick_time, shadow_duration)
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


def check_bar_pattern_ha(asset_name):
    """
    Same two-bar continuation test as check_bar_pattern() above, but
    evaluated on Heikin-Ashi bars instead of raw OHLC — this is now the
    PRIMARY entry signal (check_bar_pattern() is kept only so the old
    raw-bar approach can still be reasoned about/compared against, it's no
    longer called from the trading loop). HA's own smoothing is the point:
    a raw bar can flip color on noise alone, which is exactly what made the
    old approach's real win rate read so close to a coin flip.
    """
    tf_state = state.get("bar_tracker", {}).get(asset_name)
    if not tf_state:
        return None, None

    closed = tf_state.get("ha_closed")
    if not closed or len(closed) < 2:
        return None, None

    bar0, bar1 = closed[-1], closed[-2]

    is_long = (bar0["high"] >= bar1["high"] and bar0["low"] >= bar1["low"]
               and bar0["close"] > bar0["open"] and bar1["close"] > bar1["open"])
    is_short = (bar0["high"] <= bar1["high"] and bar0["low"] <= bar1["low"]
                and bar0["close"] < bar0["open"] and bar1["close"] < bar1["open"])

    if is_long:
        return "call", bar0["start"]
    if is_short:
        return "put", bar0["start"]
    return None, bar0["start"]


def get_htf_bias(asset_name):
    """
    Higher-timeframe trend read, from that timeframe's own latest CLOSED
    Heikin-Ashi bar — HA's smoothing means even a single HA bar's color is
    a meaningfully more reliable trend read than one raw candle would be.
    Returns "call", "put", or None.

    None means "no opinion yet" (not enough higher-timeframe history —
    e.g. right after starting, or right after switching asset/timeframe),
    NOT "disagree". The caller treats None as non-blocking, the same way
    the correlation-watch feature's "insufficient_data" verdict doesn't
    block a trade either — a filter that's actually just missing data
    shouldn't masquerade as a real veto.
    """
    tracker = state.get("bar_tracker_htf", {}).get(asset_name)
    if not tracker or not tracker.get("ha_closed"):
        return None
    last = tracker["ha_closed"][-1]
    if last["close"] > last["open"]:
        return "call"
    if last["close"] < last["open"]:
        return "put"
    return None


def _body_ratio(bar):
    """How decisively a bar closed — its body as a fraction of its own full
    high-low range (0 = pure doji/wick, 1 = closed exactly at the extreme).
    Shadow-logged only (bar0_body_ratio/bar1_body_ratio in signal_log.csv),
    following up on the one real lead found in Joe's Dec 20 data: moderate
    closes won more than very strong or very weak ones there (174 trades —
    too thin to trust yet, which is exactly why this gets logged on every
    signal going forward instead of acted on)."""
    rng = bar["high"] - bar["low"]
    if rng <= 0:
        return 0.0
    return round(abs(bar["close"] - bar["open"]) / rng, 4)


def get_payout_trend(asset_name, lookback_sec=PAYOUT_TREND_LOOKBACK_SEC):
    """
    Current payout plus how it's moved over the last `lookback_sec` —
    PocketOption's payout % reflects its own internal risk model for that
    asset, so a shift in it isn't random. payout_monitor() is what fills
    state["payout_history"]; this just reads it back. Shadow-logged only
    (payout_now/payout_trend_30s in signal_log.csv) — min_payout pass/fail
    still uses the instant value exactly as before, this never gates
    anything on its own. Returns (None, None) if there's no history yet.
    """
    hist = state.get("payout_history", {}).get(asset_name)
    if not hist:
        return None, None
    now = time.time()
    current = hist[-1][1]
    baseline = hist[0][1]
    for t, p in hist:
        if now - t <= lookback_sec:
            baseline = p
            break
    return current, round(current - baseline, 2)


def get_ha_streak(asset_name):
    """
    Length of the current run of consecutive closed HA bars (trade
    timeframe) in the same direction, ending at the most recent closed bar
    — e.g. 4 if the last 4 HA bars in a row all closed call. Shadow-logged
    only (streak_len/streak_dir in signal_log.csv) so a future CSV pull can
    check, per asset, whether a long streak tends to continue or revert
    there — instead of assuming every asset behaves the same way. Never
    gates a trade. Returns (0, None) if there's no direction history yet.
    """
    tracker = state.get("bar_tracker", {}).get(asset_name)
    hist = tracker.get("ha_dir_history") if tracker else None
    if not hist:
        return 0, None
    last_dir = hist[-1]
    if last_dir == "flat":
        return 0, "flat"
    streak = 0
    for d in reversed(hist):
        if d == last_dir:
            streak += 1
        else:
            break
    return streak, last_dir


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
    """Returns a list of (companion_asset, relationship) tuples: the
    hand-picked CORRELATION_PAIRS entries for a real pair (unchanged,
    still [] for any OTC asset — we're not guessing relationships for
    those), PLUS — for ANY asset, OTC included — a broker-STATED linked
    companion if PocketOption's own asset-info cache has one (relationship
    "linked"; see get_broker_linked_companion()). The "linked" entry is
    shadow-logged the same as everything else but deliberately never
    scored toward corr_overall_verdict (see check_correlation_agreements)
    since we don't know its sign, only that the broker says it exists."""
    companions = []
    if "_otc" not in str(asset_name).lower():
        companions.extend(CORRELATION_PAIRS.get(asset_name, []))
    linked = get_broker_linked_companion(asset_name)
    if linked and linked not in (c for c, _rel in companions):
        companions.append((linked, "linked"))
    return companions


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
        tf_state = state.get("bar_tracker", {}).get(companion_asset)
        closed_bars = list(tf_state["closed"])[-3:] if (tf_state and tf_state.get("closed")) else []

        if relationship == "linked":
            # Broker-STATED link, sign unknown — log the raw same/opposite
            # match only, never score it toward corr_overall_verdict. See
            # get_broker_linked_companion()'s comment for why.
            if len(closed_bars) < 2:
                detail_parts.append(f"{companion_asset}~:insufficient_data")
                continue
            primary_bullish = (primary_signal == "call")
            same_count = 0
            for bar in closed_bars:
                bar_bullish = bar["close"] > bar["open"]
                bar_bearish = bar["close"] < bar["open"]
                if (primary_bullish and bar_bullish) or (not primary_bullish and bar_bearish):
                    same_count += 1
            detail_parts.append(f"{companion_asset}~:same({same_count}/{len(closed_bars)})")
            continue

        sign = "+" if relationship == "positive" else "-"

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
    # Heikin-Ashi bars — what the entry signal is actually based on
    # (added 2026-12-22, replacing raw-bar pattern-following).
    "bar0_open", "bar0_high", "bar0_low", "bar0_close",
    "bar1_open", "bar1_high", "bar1_low", "bar1_close",
    # Raw OHLC bars, kept alongside for comparing old vs. new.
    "raw_bar0_open", "raw_bar0_high", "raw_bar0_low", "raw_bar0_close",
    "raw_bar1_open", "raw_bar1_high", "raw_bar1_low", "raw_bar1_close",
    # Multi-timeframe confirmation — the higher timeframe used, its bias,
    # and whether it agreed, disagreed (never reaches here — those trades
    # are suppressed before firing) or had insufficient history yet.
    "htf_seconds", "htf_bias", "htf_agreement",
    # --- SHADOW MULTI-PAIR CORRELATION LOGGING (added 2026-12-14) ---
    # Pure logging, never gates a trade. Records what a correlation-based
    # confirmation filter WOULD have said at the moment each real signal
    # fired, so we can measure afterward (same way the bar-pattern lead
    # and the hour-of-day lead were measured) whether it actually would
    # have helped before ever letting it block a real trade. Real pairs
    # only for now, per explicit instruction — OTC pricing isn't confirmed
    # to preserve real interbank correlation relationships.
    "corr_details", "corr_total_checked", "corr_total_agree", "corr_overall_verdict",
    # --- SHADOW "HIDDEN NUMBER" LEADING-INDICATOR LOGGING (added 2026-12-23) ---
    # None of these gate a trade. See the comment block above HTF_MULTIPLIER
    # for what each one is and why it was picked.
    "bar0_body_ratio", "bar1_body_ratio",
    "bar0_tick_count", "bar0_decel_ratio", "bar0_reversal_count",
    "payout_now", "payout_trend_30s",
    "streak_len", "streak_dir",
    "bar0_vol_regime_ratio",
    # --- Asset-info fields (added 2026-12-24) ---
    "asset_tradable", "asset_type", "asset_allowed_expiries", "duration_allowed",
    # --- Early-tick agreement (added 2027-01-02) — see _early_tick_agreement() ---
    "early_tick_agree",
    # --- Post-entry agreement (added 2027-01-02) — see _post_entry_agreement().
    # entry_time is logged alongside it mainly so the check can be reproduced/
    # audited from the CSV alone, not because anything else reads it back.
    "entry_time", "post_entry_agree",
]


_signal_log_header_checked = False  # see _ensure_signal_log_header() below


def _ensure_signal_log_header():
    """
    One-time fix for a long-running bug: _SIGNAL_LOG_FIELDS has grown several
    times (32 -> 42 -> 46 columns, as new fields were added on 2026-12-22,
    2026-12-23, 2026-12-24) but log_trade_csv() below only ever wrote the
    header line once, the very first time signal_log.csv was created months
    ago. Every row since then has been written with the CURRENT (wider)
    field list, but the header at the top of the file never caught up — so
    the file has one stale 32-column header sitting over rows of three
    different widths. This doesn't lose any data (every row already has the
    right values in the right field order), it just makes the file
    mis-labeled for anything that parses it by header name.

    Rewrites ONLY the first line, in place, to match the current
    _SIGNAL_LOG_FIELDS — every data row is left completely untouched. Runs
    at most once per process (guarded by _signal_log_header_checked), not on
    every single trade write.
    """
    global _signal_log_header_checked
    if _signal_log_header_checked:
        return
    _signal_log_header_checked = True
    try:
        if not os.path.exists(SIGNAL_LOG_PATH):
            return
        with open(SIGNAL_LOG_PATH, "r", newline="", encoding="utf-8") as f:
            lines = f.readlines()
        if not lines:
            return
        current_header = lines[0].rstrip("\r\n").split(",")
        correct_header = _SIGNAL_LOG_FIELDS
        if current_header != correct_header:
            lines[0] = ",".join(correct_header) + "\n"
            with open(SIGNAL_LOG_PATH, "w", newline="", encoding="utf-8") as f:
                f.writelines(lines)
            logging.info(
                f"🛠️ signal_log.csv header fixed in place: was {len(current_header)} columns, "
                f"now {len(correct_header)} — no data rows were changed."
            )
    except Exception as e:
        logging.debug(f"_ensure_signal_log_header failed (non-fatal): {e}")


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
        _ensure_signal_log_header()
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


# =============================================================================
# SHADOW STRATEGIES (added 2026-12-26)
# =============================================================================
# Three experimental entry ideas, each running independently of (and without
# ever affecting) the real HA two-bar strategy or any real order:
#
#   1. WICK/REJECTION  — a closed bar with a small body and one long wick is
#      read as a rejection of that wick's push; bet the opposite direction.
#   2. TICK MOMENTUM    — judged INTRABAR, before the bar even closes, from
#      the raw tick flow so far (direction + how choppy it's been).
#   3. VOL SQUEEZE      — a closed bar whose range is unusually tight
#      (vol_regime_ratio below threshold) is read as a squeeze; bet that
#      bar's own close direction, expecting the next bar to expand that way.
#
# Every virtual trade created here is resolved purely from this engine's own
# live price feed — the same ticks on_live_tick() already processes for the
# real strategy — NEVER from PocketOption's order result or page, since
# there is no real order behind any of these. See _shadow_fire() /
# _shadow_resolve_due() below for the create/resolve mechanics.

SHADOW_WICK_BODY_RATIO_MAX = 0.4     # body must be under 40% of the bar's range
SHADOW_WICK_RATIO_MIN = 2.0          # the longer wick must be >= 2x the shorter one
SHADOW_TICK_MOMENTUM_MIN_TICKS = 15  # fire once the forming bar has at least this many ticks
SHADOW_TICK_MOMENTUM_MAX_REVERSALS = 3  # and hasn't reversed direction more than this often
RECOVERY_TICK_MOMENTUM_MAX_AGE = 120    # seconds — how stale a tick-momentum read can be
                                         # and still be used on tick_momentum's own turn in
                                         # the turn-based hand-off (step 2+, even steps).
                                         # Older than this, it's skipped rather than traded on.
SHADOW_VOL_SQUEEZE_MAX_RATIO = 0.7   # vol_regime_ratio below this counts as a squeeze

# ADDED (2026-12-31) — vol_squeeze "persistence + decisiveness" filter, built
# to replace wick_rejection in the live 3-way rotation (per-trade win rate on
# its own turn was underperforming both the real strategy and tick_momentum).
# See shadow_check_vol_squeeze_filtered() / _vol_squeeze_update_persistence().
SHADOW_VOL_SQUEEZE_PERSIST_BARS = 2        # consecutive squeeze-qualifying closed
                                            # bars required before it's allowed to
                                            # fire at all (filters out a single
                                            # quiet tick that isn't a real
                                            # compression)
SHADOW_VOL_SQUEEZE_MIN_BODY_RATIO = 0.35   # the breakout bar itself must close with
                                            # at least this much conviction (filters
                                            # out a near-doji close that doesn't
                                            # actually commit to a direction)

# CHANGED (2027-01-02): TM_CONFIRM_STREAK_NEEDED (previously 2 consecutive
# silent WINS required) removed — see the RECOVERY-TURN CONFIRMATION STATE
# comment in the initial `state` dict for why. The condition is now a single
# silent LOSS (tracked via "tm_confirm_last_loss"), not a count, so there's
# no threshold constant left to tune here.

SHADOW_LOG_PATH = "shadow_strategies_log.csv"
_SHADOW_LOG_FIELDS = [
    "timestamp", "strategy", "asset", "direction", "entry_price", "exit_price",
    "entry_time", "expiry_time", "duration", "outcome", "trade_id",
    # --- Early-tick agreement (added 2027-01-02) — see _early_tick_agreement() ---
    "early_tick_agree",
    # --- Post-entry agreement (added 2027-01-02) — see _post_entry_agreement() ---
    "post_entry_agree",
]

_shadow_log_header_checked = False  # see _ensure_shadow_log_header() below


def _ensure_shadow_log_header():
    """Same one-time in-place header fix as _ensure_signal_log_header(),
    applied here too now that _SHADOW_LOG_FIELDS has grown past its
    original shape (added 2027-01-02, adding early_tick_agree) — without
    this, every row written from here on would have one more value than
    the file's existing header names, the same ragged-CSV problem already
    hit once on session_pattern_log.csv. Rewrites ONLY the first line, in
    place; every data row is left untouched (they're always written with
    the CURRENT field list regardless)."""
    global _shadow_log_header_checked
    if _shadow_log_header_checked:
        return
    _shadow_log_header_checked = True
    try:
        if not os.path.exists(SHADOW_LOG_PATH):
            return
        with open(SHADOW_LOG_PATH, "r", newline="", encoding="utf-8") as f:
            lines = f.readlines()
        if not lines:
            return
        current_header = lines[0].rstrip("\r\n").split(",")
        if current_header != _SHADOW_LOG_FIELDS:
            lines[0] = ",".join(_SHADOW_LOG_FIELDS) + "\n"
            with open(SHADOW_LOG_PATH, "w", newline="", encoding="utf-8") as f:
                f.writelines(lines)
            logging.info(
                f"🛠️ shadow_strategies_log.csv header fixed in place: was {len(current_header)} "
                f"columns, now {len(_SHADOW_LOG_FIELDS)} — no data rows were changed."
            )
    except Exception as e:
        logging.debug(f"_ensure_shadow_log_header failed (non-fatal): {e}")


def log_shadow_trade_csv(row: dict):
    """One row per RESOLVED virtual trade. Separate file from signal_log.csv
    on purpose, so shadow/experimental results never mix with or get
    mistaken for real trade history."""
    try:
        _ensure_shadow_log_header()
        file_exists = os.path.exists(SHADOW_LOG_PATH)
        with open(SHADOW_LOG_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=_SHADOW_LOG_FIELDS)
            if not file_exists:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in _SHADOW_LOG_FIELDS})
    except Exception as e:
        logging.debug(f"log_shadow_trade_csv failed: {e}")


# =============================================================================
# SESSION-PATTERN TICK LOGGING (ADDED 2026-12-31/2027-01-01, per Dan) — the
# idea he raised: since OTC assets are broker-generated, not real market
# feeds, any usable pattern is more likely to be a SESSION-SPECIFIC rhythm
# (how THIS asset is behaving right now) than a fixed, reusable strategy.
# This continuously profiles every traded asset's short-term tick behavior —
# fluctuation, direction-flip count, and high/low range over several fixed
# time windows — independent of bar boundaries, so it isn't thrown away and
# rebuilt every time a bar happens to close like the existing per-bar tick
# stats are. PURE LOGGING — reads nothing that gates a trade, exactly like
# every other shadow-logging feature. See _session_pattern_update(), called
# from on_live_tick() for every asset a tick arrives for.
# =============================================================================
SESSION_PATTERN_WINDOWS = [1, 3, 5, 10, 15, 30, 60]   # seconds — covers every
                                                        # window Dan asked for:
                                                        # fluctuation/flips at
                                                        # 1/3/5/10s, peak/low
                                                        # range at 5/10/15/30/60s
SESSION_PATTERN_BUFFER_SECONDS = 65   # how far back each asset's tick buffer
                                       # keeps — a few seconds past the
                                       # largest window above, so that window
                                       # always has full coverage
SESSION_PATTERN_LOG_INTERVAL = 1.0    # seconds between logged rows per asset —
                                       # ticks arrive far more often than this;
                                       # logging every single one would flood
                                       # the file for no extra insight, since
                                       # the windows themselves already smooth
                                       # over that granularity

SESSION_PATTERN_LOG_PATH = "session_pattern_log.csv"
_SESSION_PATTERN_FIELDS = ["timestamp", "asset", "price"]
for _w in SESSION_PATTERN_WINDOWS:
    _SESSION_PATTERN_FIELDS += [
        f"high_{_w}s", f"low_{_w}s", f"flips_{_w}s", f"net_move_{_w}s", f"tick_count_{_w}s",
        # ADDED (2027-01-01, diagnostics pass) — per-window analogs of the
        # existing per-bar diagnostics (bar0_body_ratio, bar0_vol_regime_ratio,
        # bar0_decel_ratio), plus flip density (flips normalized by tick
        # count, so windows with different tick rates stay comparable) —
        # all requested by Dan so nothing from the per-bar diagnostics is
        # left uncovered here, however small.
        f"body_ratio_{_w}s", f"vol_regime_ratio_{_w}s", f"decel_ratio_{_w}s", f"flip_density_{_w}s",
    ]
# Tick-level streak analog — NOT per-window (one running streak per asset,
# based on the 1-second window's net_move sign each time a row logs; see
# "session_pattern_streak" in state). Logged once per row, same as price.
_SESSION_PATTERN_FIELDS += ["tick_streak_dir", "tick_streak_len"]


_session_pattern_header_verified = False  # checked once per process start, see below


def log_session_pattern_csv(row: dict):
    """One row per asset, at most once every SESSION_PATTERN_LOG_INTERVAL
    seconds. Separate file, same reasoning as log_shadow_trade_csv — this
    never gates a trade, it's purely for spotting a session-specific rhythm
    later.

    FIXED (2027-01-01): a header is normally only ever written once, the
    moment this file is first created. But this file's row shape has
    already changed once (adding body_ratio_Ws/vol_regime_ratio_Ws/
    decel_ratio_Ws/flip_density_Ws/tick_streak_* on top of the original
    per-window fields), and a restart onto a NEW field list just kept
    appending rows under the OLD header without either side noticing — a
    ragged CSV (wrong field count past that point) that a straight
    pd.read_csv can't open. So, once per process start, the file's actual
    first line gets compared against the CURRENT field list; if they don't
    match, a blank separator line plus a fresh header goes in before the
    new rows, so the file stays self-describing from that point on (readable
    in clearly-marked sections) instead of silently misaligning."""
    global _session_pattern_header_verified
    try:
        file_exists = os.path.exists(SESSION_PATTERN_LOG_PATH)
        needs_header = not file_exists

        if file_exists and not _session_pattern_header_verified:
            try:
                with open(SESSION_PATTERN_LOG_PATH, "r", encoding="utf-8") as rf:
                    existing_header = rf.readline().strip().split(",")
            except Exception:
                existing_header = []
            if existing_header != _SESSION_PATTERN_FIELDS:
                needs_header = True
                logging.warning(
                    "session_pattern_log.csv's field list changed since this file was last "
                    "written to — starting a new, freshly-headered section instead of silently "
                    "misaligning rows under the old header."
                )

        with open(SESSION_PATTERN_LOG_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=_SESSION_PATTERN_FIELDS)
            if needs_header:
                if file_exists:
                    f.write("\n")  # blank line marks the start of a new section
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in _SESSION_PATTERN_FIELDS})

        _session_pattern_header_verified = True
    except Exception as e:
        logging.debug(f"log_session_pattern_csv failed: {e}")


def _session_pattern_update(asset_name, tick_time, price):
    """Appends this tick to the asset's rolling buffer, trims anything older
    than SESSION_PATTERN_BUFFER_SECONDS, and — throttled to once every
    SESSION_PATTERN_LOG_INTERVAL seconds per asset — computes and logs, for
    EVERY window in SESSION_PATTERN_WINDOWS: the high, the low, the number of
    direction flips, the net move, how many ticks fed it, and (2027-01-01,
    diagnostics pass) four more fields per window mirroring the existing
    per-bar diagnostics so nothing from that side is left out here:

      - body_ratio_Ws   — abs(net_move)/range, same formula as _body_ratio()
                          but over this window instead of one closed bar.
      - vol_regime_ratio_Ws — this window's range vs. the average of the
                          PRIOR VOL_HISTORY_LEN rows' ranges for that same
                          window length, same idea as bar0_vol_regime_ratio's
                          range_history, kept separately per window length
                          since a 1s range and a 60s range aren't comparable.
      - decel_ratio_Ws  — same formula as _compute_tick_stats()'s decel_ratio
                          (second-half move / first-half move, ticks split
                          at the midpoint), computed on this window's ticks.
      - flip_density_Ws — flips_Ws / tick_count_Ws, so windows with more or
                          fewer ticks in them (feed rate varies) stay
                          comparable to each other.

    Plus one tick-level streak analog (not per-window): tick_streak_dir/
    tick_streak_len, counting consecutive LOGGED ROWS whose 1-second window
    net_move had the same sign — the closest tick-level equivalent of
    get_ha_streak()'s bar-based streak_len/streak_dir, since session-pattern
    logging has no bar boundaries to count streaks over.

    A window with fewer than 2 ticks in it yet (e.g. right after start/asset
    switch) logs blank for that window rather than a misleading zero."""
    buf = state.setdefault("session_tick_buffer", {}).setdefault(asset_name, deque())
    buf.append((tick_time, price))
    cutoff = tick_time - SESSION_PATTERN_BUFFER_SECONDS
    while buf and buf[0][0] < cutoff:
        buf.popleft()

    last_log = state.setdefault("session_pattern_last_log", {}).get(asset_name, 0)
    if tick_time - last_log < SESSION_PATTERN_LOG_INTERVAL:
        return
    state["session_pattern_last_log"][asset_name] = tick_time

    row = {"timestamp": tick_time, "asset": asset_name, "price": price}
    buf_list = list(buf)
    range_hist_by_w = state.setdefault("session_pattern_range_history", {}).setdefault(asset_name, {})
    one_sec_net_move = None

    for w in SESSION_PATTERN_WINDOWS:
        window_start = tick_time - w
        window_prices = [p for (t, p) in buf_list if t >= window_start]
        if len(window_prices) < 2:
            row[f"high_{w}s"] = ""
            row[f"low_{w}s"] = ""
            row[f"flips_{w}s"] = ""
            row[f"net_move_{w}s"] = ""
            row[f"tick_count_{w}s"] = len(window_prices)
            row[f"body_ratio_{w}s"] = ""
            row[f"vol_regime_ratio_{w}s"] = ""
            row[f"decel_ratio_{w}s"] = ""
            row[f"flip_density_{w}s"] = ""
            continue

        flips = 0
        last_dir = 0
        for i in range(1, len(window_prices)):
            d = window_prices[i] - window_prices[i - 1]
            if d == 0:
                continue
            cur_dir = 1 if d > 0 else -1
            if last_dir != 0 and cur_dir != last_dir:
                flips += 1
            last_dir = cur_dir

        w_high = max(window_prices)
        w_low = min(window_prices)
        net_move = window_prices[-1] - window_prices[0]
        tick_count = len(window_prices)

        row[f"high_{w}s"] = w_high
        row[f"low_{w}s"] = w_low
        row[f"flips_{w}s"] = flips
        row[f"net_move_{w}s"] = round(net_move, 6)
        row[f"tick_count_{w}s"] = tick_count
        row[f"flip_density_{w}s"] = round(flips / tick_count, 4)

        if w == 1:
            one_sec_net_move = net_move

        # body_ratio_Ws — same formula as _body_ratio(): decisiveness of the
        # net move relative to how far price actually ranged in the window.
        w_range = w_high - w_low
        row[f"body_ratio_{w}s"] = round(abs(net_move) / w_range, 4) if w_range > 0 else 0.0

        # vol_regime_ratio_Ws — this window's range vs. the rolling average
        # of its own PRIOR ranges (per window length), mirroring
        # bar0_vol_regime_ratio's range_history exactly, just keyed per w.
        hist = range_hist_by_w.setdefault(w, deque(maxlen=VOL_HISTORY_LEN))
        avg_prior_range = (sum(hist) / len(hist)) if hist else None
        row[f"vol_regime_ratio_{w}s"] = (
            round(w_range / avg_prior_range, 4) if avg_prior_range and avg_prior_range > 0 else ""
        )
        hist.append(w_range)

        # decel_ratio_Ws — same formula as _compute_tick_stats()'s
        # decel_ratio, on this window's own ticks, split at the midpoint.
        if tick_count < 4:
            row[f"decel_ratio_{w}s"] = ""
        else:
            mid = tick_count // 2
            first_half_move = window_prices[mid] - window_prices[0]
            second_half_move = window_prices[-1] - window_prices[mid]
            row[f"decel_ratio_{w}s"] = (
                round(second_half_move / first_half_move, 4) if first_half_move != 0 else 0.0
            )

    # Tick-level streak analog, built once per logged row from the 1s
    # window's net_move sign (falls back to "flat"/0 if the 1s window
    # wasn't populated yet, same as get_ha_streak()'s own "flat" handling).
    streaks = state.setdefault("session_pattern_streak", {})
    prev = streaks.get(asset_name, {"dir": None, "len": 0})
    if one_sec_net_move is None or one_sec_net_move == 0:
        cur_dir = "flat"
    else:
        cur_dir = "call" if one_sec_net_move > 0 else "put"
    if cur_dir == "flat":
        new_len = 0
    elif prev["dir"] == cur_dir:
        new_len = prev["len"] + 1
    else:
        new_len = 1
    streaks[asset_name] = {"dir": cur_dir, "len": new_len}
    row["tick_streak_dir"] = cur_dir
    row["tick_streak_len"] = new_len

    log_session_pattern_csv(row)

    # Cached for _bad_stretch_update() to reuse without recomputing — this
    # function is throttled to once a second per asset, while bars close
    # less often than that anyway, so there's always a reasonably fresh
    # flip_density reading sitting here by the time a bar closes.
    state.setdefault("session_pattern_latest", {})[asset_name] = {
        "flip_density_10s": row.get("flip_density_10s", ""),
        "flip_density_30s": row.get("flip_density_30s", ""),
    }


# =============================================================================
# BAD-STRETCH COMPOSITE (added 2027-01-02, per Dan) — LOGGING ONLY, never
# gates or pauses anything. Follow-up to the decel_ratio gate: checking the
# 7/8-loss chains in the 2027-01-02 signal_log showed that a single bar's own
# diagnostics (decel_ratio, reversal_ratio, vol_regime_ratio) read no
# differently inside those chains than outside them — a "bad stretch" isn't
# something one bar announces on its own. What the earlier, very first
# 10-loss chain DID show, and what flip_density_10s's real (if modest) edge
# against actual trade outcomes also pointed at, is that it shows up as a
# RUN of behavior over several seconds to several bars, not a single
# snapshot. This logs three such rolling reads per asset, every time a bar
# closes on the trade timeframe, so they can be checked against real
# win/loss the same way decel_ratio was before anything is ever gated on
# them:
#   - decel_fail_rate_lastN — fraction of the last BAD_STRETCH_BAR_HISTORY_LEN
#     closed bars (any asset, regardless of whose turn it was) with
#     decel_ratio <= 0 (see the decel_ratio gate's own reasoning above).
#   - reversal_ratio_trend_lastN — avg reversal_ratio (reversal_count/
#     tick_count) over the second half of that same bar history minus the
#     first half; positive means it's been getting choppier bar over bar,
#     negative means it's been calming down.
#   - flip_density_10s/30s — pulled straight from session_pattern_latest
#     (the continuous tick-level read, independent of bar closes or whose
#     turn it is), not recomputed here.
# No combined "score" is logged — there's no data yet to justify any
# particular weighting between these three, so they're kept as separate
# columns to check individually (and against each other) once enough real
# trades have happened alongside them.
# =============================================================================
BAD_STRETCH_BAR_HISTORY_LEN = 8  # closed bars of decel_ratio/reversal_ratio history kept per asset

BAD_STRETCH_LOG_PATH = "bad_stretch_log.csv"
_BAD_STRETCH_FIELDS = [
    "timestamp", "asset", "bars_in_history",
    "decel_ratio_last", "decel_fail_rate_lastN",
    "reversal_ratio_last", "reversal_ratio_trend_lastN",
    "flip_density_10s", "flip_density_30s",
]

_bad_stretch_header_checked = False  # same once-per-process header-mismatch check as the other logs


def log_bad_stretch_csv(row: dict):
    """Mirrors log_session_pattern_csv()'s header-mismatch handling exactly
    (blank line + fresh header if the field list ever changes) — see that
    function's own docstring for why. Logging only, never gates a trade."""
    global _bad_stretch_header_checked
    try:
        file_exists = os.path.exists(BAD_STRETCH_LOG_PATH)
        needs_header = not file_exists

        if file_exists and not _bad_stretch_header_checked:
            try:
                with open(BAD_STRETCH_LOG_PATH, "r", encoding="utf-8") as rf:
                    existing_header = rf.readline().strip().split(",")
            except Exception:
                existing_header = []
            if existing_header != _BAD_STRETCH_FIELDS:
                needs_header = True
                logging.warning(
                    "bad_stretch_log.csv's field list changed since this file was last "
                    "written to — starting a new, freshly-headered section instead of silently "
                    "misaligning rows under the old header."
                )

        with open(BAD_STRETCH_LOG_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=_BAD_STRETCH_FIELDS)
            if needs_header:
                if file_exists:
                    f.write("\n")
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in _BAD_STRETCH_FIELDS})

        _bad_stretch_header_checked = True
    except Exception as e:
        logging.debug(f"log_bad_stretch_csv failed: {e}")


def _bad_stretch_update(asset_name, closed_bar):
    """Called once per asset every time a NEW bar closes on the trade
    timeframe (see on_live_tick()). Appends this bar's decel_ratio/
    reversal_ratio to a short rolling history and logs the composite reads
    described above. Pure logging — reads closed_bar["tick_stats"], already
    computed by _advance_bar_tracker(), nothing new measured here."""
    tick_stats = closed_bar.get("tick_stats") or {}
    tick_count = tick_stats.get("tick_count", 0)
    decel_ratio = tick_stats.get("decel_ratio", 0.0)
    reversal_ratio = (tick_stats.get("reversal_count", 0) / tick_count) if tick_count else 0.0

    hist = state.setdefault("bad_stretch_bar_history", {}).setdefault(
        asset_name, deque(maxlen=BAD_STRETCH_BAR_HISTORY_LEN)
    )
    hist.append({"decel_ratio": decel_ratio, "reversal_ratio": reversal_ratio})

    n = len(hist)
    decel_fail_rate = sum(1 for b in hist if b["decel_ratio"] <= 0) / n

    if n >= 4:
        mid = n // 2
        first_half = [b["reversal_ratio"] for b in list(hist)[:mid]]
        second_half = [b["reversal_ratio"] for b in list(hist)[mid:]]
        reversal_ratio_trend = round(
            (sum(second_half) / len(second_half)) - (sum(first_half) / len(first_half)), 4
        )
    else:
        reversal_ratio_trend = ""

    latest_session = state.get("session_pattern_latest", {}).get(asset_name, {})

    row = {
        "timestamp": closed_bar.get("start", time.time()),
        "asset": asset_name,
        "bars_in_history": n,
        "decel_ratio_last": decel_ratio,
        "decel_fail_rate_lastN": round(decel_fail_rate, 4),
        "reversal_ratio_last": round(reversal_ratio, 4),
        "reversal_ratio_trend_lastN": reversal_ratio_trend,
        "flip_density_10s": latest_session.get("flip_density_10s", ""),
        "flip_density_30s": latest_session.get("flip_density_30s", ""),
    }
    log_bad_stretch_csv(row)


# ADDED (2027-01-02) — per Dan's "build this" on the early-tick/reversal
# discussion from 2027-01-01: rather than inferring from two separate
# datasets (the session-pattern population stats vs. signal_log/shadow
# outcomes), log the SAME same-side/reversal read directly on every live
# AND shadow trade, at its own entry moment, so it becomes a column sitting
# right next to win/loss — "did trades where the early tick agreed with the
# trade's own direction win more than trades where it didn't?" becomes a
# single direct query instead of an inference.
EARLY_TICK_LOOKBACK_SEC = 3   # matches the "last 3 seconds" read discussed


def _early_tick_agreement(asset_name, direction, at_time):
    """Whether the raw tick movement in the EARLY_TICK_LOOKBACK_SEC seconds
    up to `at_time` already agreed with `direction` ('call'/'put') BEFORE
    this trade fired. Reuses the SAME rolling tick buffer session-pattern
    logging already keeps (state["session_tick_buffer"]) — no new buffer of
    its own, and this never gates anything, pure logging like everything
    else in this block.

    Returns "agree", "disagree", "flat" (net move was exactly zero), or
    "insufficient_data" (fewer than 2 ticks in that window — e.g. right
    after an asset switch, or the buffer hasn't caught up yet)."""
    buf = state.get("session_tick_buffer", {}).get(asset_name)
    if not buf:
        return "insufficient_data"
    window_start = at_time - EARLY_TICK_LOOKBACK_SEC
    prices = [p for (t, p) in buf if window_start <= t <= at_time]
    if len(prices) < 2:
        return "insufficient_data"
    net_move = prices[-1] - prices[0]
    if net_move == 0:
        return "flat"
    same_side = (net_move > 0 and direction == "call") or (net_move < 0 and direction == "put")
    return "agree" if same_side else "disagree"


# ADDED (2027-01-02), per Dan's "first three trades, first 3 seconds of 10
# seconds" question: _early_tick_agreement() above looks BACKWARD from entry
# (tick movement before the trade ever fired). This looks FORWARD instead —
# whether real price movement in the POST_ENTRY_LOOKAHEAD_SEC seconds AFTER
# entry already agreed with the trade's direction, i.e. did the trade
# immediately start moving the right way once it was actually live.
#
# Checked against a partial sample (158 of 579 first-three-trade signals,
# limited by session-pattern coverage that day): trades right immediately
# after entry still flipped before expiry 48.8% of the time (barely better
# than a coin flip), while trades wrong immediately after entry recovered
# only 44.7% of the time (55.3% stayed wrong) — a real, if still thin-sample,
# asymmetry. This logs the same read on every live and shadow trade going
# forward for full coverage instead of that partial reconstruction.
POST_ENTRY_LOOKAHEAD_SEC = 3        # matches EARLY_TICK_LOOKBACK_SEC's "3 seconds",
                                     # just measured after entry instead of before
POST_ENTRY_MATCH_TOLERANCE_SEC = 1.5  # how close a buffered tick must be to
                                     # entry_time+POST_ENTRY_LOOKAHEAD_SEC to count
                                     # as "the" reading for that moment


def _post_entry_agreement(asset_name, direction, entry_time, entry_price):
    """Whether real price movement in the POST_ENTRY_LOOKAHEAD_SEC seconds
    AFTER entry already agreed with `direction`. MUST be called at
    resolution time (after the trade's own expiry), not at signal time —
    the ticks this needs haven't happened yet when a trade fires. By
    resolution, entry_time+POST_ENTRY_LOOKAHEAD_SEC is safely still inside
    session-pattern's SESSION_PATTERN_BUFFER_SECONDS trailing window for any
    realistic trade duration. Reuses the same rolling tick buffer as
    _early_tick_agreement() — no new buffer of its own — and never gates
    anything, pure logging.

    Returns "agree", "disagree", "flat" (price unchanged), or
    "insufficient_data" (no buffered tick close enough to
    entry_time+POST_ENTRY_LOOKAHEAD_SEC, or entry_time/entry_price missing)."""
    if entry_time is None or entry_price is None:
        return "insufficient_data"
    buf = state.get("session_tick_buffer", {}).get(asset_name)
    if not buf:
        return "insufficient_data"
    target_time = entry_time + POST_ENTRY_LOOKAHEAD_SEC
    best = None
    best_dt = None
    for (t, p) in buf:
        dt = abs(t - target_time)
        if dt <= POST_ENTRY_MATCH_TOLERANCE_SEC and (best_dt is None or dt < best_dt):
            best, best_dt = p, dt
    if best is None:
        return "insufficient_data"
    moved = best - entry_price
    if moved == 0:
        return "flat"
    same_side = (moved > 0 and direction == "call") or (moved < 0 and direction == "put")
    return "agree" if same_side else "disagree"


def shadow_check_wick_rejection(ha_bar0):
    """Idea #2. Small body + one long wick on the just-closed HA bar ->
    bet the reversal of whichever side the long wick pushed into.
    Returns 'call', 'put', or None."""
    try:
        o, h, l, c = ha_bar0["open"], ha_bar0["high"], ha_bar0["low"], ha_bar0["close"]
    except (KeyError, TypeError):
        return None
    full_range = h - l
    if full_range <= 0:
        return None
    body_ratio = abs(c - o) / full_range
    if body_ratio >= SHADOW_WICK_BODY_RATIO_MAX:
        return None
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l
    if upper_wick > SHADOW_WICK_RATIO_MIN * max(lower_wick, 1e-9):
        return "put"   # rejected an upward push -> bet it falls
    if lower_wick > SHADOW_WICK_RATIO_MIN * max(upper_wick, 1e-9):
        return "call"  # rejected a downward push -> bet it rises
    return None


def shadow_check_vol_squeeze(raw_bar0):
    """Idea #4. A just-closed raw bar whose range is well below its recent
    average (a squeeze) -> bet that bar's own close direction, expecting
    the next bar to expand out of the squeeze that way.
    Returns 'call', 'put', or None."""
    ratio = raw_bar0.get("vol_regime_ratio")
    if ratio is None or ratio >= SHADOW_VOL_SQUEEZE_MAX_RATIO:
        return None
    o, c = raw_bar0.get("open"), raw_bar0.get("close")
    if o is None or c is None:
        return None
    if c > o:
        return "call"
    if c < o:
        return "put"
    return None


def _vol_squeeze_update_persistence(asset_name, raw_bar0):
    """Updates and returns the length of this asset's CURRENT consecutive
    closed-bar squeeze streak (vol_regime_ratio under
    SHADOW_VOL_SQUEEZE_MAX_RATIO). Must be called exactly ONCE per newly
    closed bar — from on_live_tick(), the single place this counter is
    allowed to change — so that shadow_check_vol_squeeze_filtered() (called
    from both the always-on shadow logger and vol_squeeze's live turn) can
    read it as many times as it needs without ever double-counting the same
    bar."""
    counts = state.setdefault("vol_squeeze_persist_count", {})
    ratio = raw_bar0.get("vol_regime_ratio")
    if ratio is None or ratio >= SHADOW_VOL_SQUEEZE_MAX_RATIO:
        counts[asset_name] = 0
    else:
        counts[asset_name] = counts.get(asset_name, 0) + 1
    return counts[asset_name]


def shadow_check_vol_squeeze_filtered(asset_name, raw_bar0):
    """Idea #4, tightened per Dan's 2026-12-31 request, replacing
    wick_rejection in the live 3-way rotation. Same underlying squeeze read
    as shadow_check_vol_squeeze(), but only acts once:
      1. PERSISTENCE — the squeeze has HELD for SHADOW_VOL_SQUEEZE_PERSIST_BARS
         consecutive closed bars (_vol_squeeze_update_persistence() must
         already have been called for this bar before this is), not just
         shown up once on a single quiet tick, and
      2. DECISIVENESS — the breakout bar itself closed with real conviction
         (body_ratio >= SHADOW_VOL_SQUEEZE_MIN_BODY_RATIO), not a near-doji
         that doesn't actually commit to a direction.
    Purely a read of already-updated state — safe to call from both the
    always-on shadow logger (for side-by-side comparison against the plain,
    unfiltered vol_squeeze) and vol_squeeze's live turn, without risk of
    double-counting anything. Returns 'call', 'put', or None."""
    counts = state.get("vol_squeeze_persist_count", {})
    if counts.get(asset_name, 0) < SHADOW_VOL_SQUEEZE_PERSIST_BARS:
        return None
    o, h, l, c = raw_bar0.get("open"), raw_bar0.get("high"), raw_bar0.get("low"), raw_bar0.get("close")
    if o is None or c is None or h is None or l is None:
        return None
    full_range = h - l
    if full_range <= 0:
        return None
    body_ratio = abs(c - o) / full_range
    if body_ratio < SHADOW_VOL_SQUEEZE_MIN_BODY_RATIO:
        return None
    if c > o:
        return "call"
    if c < o:
        return "put"
    return None


def _reset_recovery_turn_state(asset_name):
    """Clears the per-asset confirmation-gated recovery-turn state (see the
    RECOVERY-TURN CONFIRMATION STATE block in the initial `state` dict) —
    called whenever a new recovery chain starts (a win resets the ladder
    back to step 0) or the active asset changes, so confirmation progress
    never leaks across chains or onto an asset it doesn't belong to.
    vol_squeeze_persist_count is deliberately NOT touched here — it tracks
    an ongoing market condition, not chain progress, so it only resets on
    asset switch (see the reset sites that clear it directly)."""
    if not asset_name:
        return
    state.get("tm_chain_turn_count", {}).pop(asset_name, None)
    state.get("tm_confirm_last_loss", {}).pop(asset_name, None)
    state.get("tm_confirm_pending", {}).pop(asset_name, None)


def _shadow_fire(strategy, asset_name, direction, entry_price, entry_time, duration):
    """Records one virtual trade — never places a real order, never touches
    stake/balance/daily_profit. Just queues it for resolution against the
    live price feed once its expiry time passes."""
    trade = {
        "id": str(uuid.uuid4()),
        "strategy": strategy,
        "asset": asset_name,
        "direction": direction,
        "entry_price": entry_price,
        "entry_time": entry_time,
        "expiry_time": entry_time + duration,
        "duration": duration,
    }
    state["shadow_trades"].append(trade)
    logging.info(
        f"🧪 SHADOW [{strategy}]: {direction.upper()} on {asset_name} @ {entry_price} "
        f"(virtual only — no real order placed)"
    )


def _shadow_resolve_due(asset_name, price, tick_time):
    """Checks pending virtual trades for this asset whose expiry has passed,
    settles them against the CURRENT live tick price (the nearest real price
    this engine has to that expiry moment), and logs the result. Never reads
    or waits on anything from PocketOption's own order/page result."""
    pending = state.get("shadow_trades", [])
    if not pending:
        return
    still_pending = []
    for t in pending:
        if t["asset"] != asset_name or tick_time < t["expiry_time"]:
            still_pending.append(t)
            continue
        entry_price = t["entry_price"]
        if price > entry_price:
            actual = "call"
        elif price < entry_price:
            actual = "put"
        else:
            actual = None
        if actual is None:
            outcome = "DRAW"
        else:
            outcome = "WIN" if actual == t["direction"] else "LOSS"
        logging.info(
            f"🧪 SHADOW [{t['strategy']}] RESOLVED: {t['direction'].upper()} on {asset_name} "
            f"entry={entry_price} exit={price} -> {outcome}"
        )
        log_shadow_trade_csv({
            "timestamp": tick_time, "strategy": t["strategy"], "asset": asset_name,
            "direction": t["direction"], "entry_price": entry_price, "exit_price": price,
            "entry_time": t["entry_time"], "expiry_time": t["expiry_time"],
            "duration": t["duration"], "outcome": outcome, "trade_id": t["id"],
            "early_tick_agree": _early_tick_agreement(asset_name, t["direction"], t["entry_time"]),
            "post_entry_agree": _post_entry_agreement(asset_name, t["direction"], t["entry_time"], t["entry_price"]),
        })

        # ADDED (2026-12-31), CHANGED (2027-01-02) — tick_momentum's silent
        # confirmation bookkeeping. A "tick_momentum_confirm" trade is one
        # fired silently by tick_momentum's own turn (not the always-on
        # background shadow logger) while it's waiting for the condition
        # that lets the next turn go live — see the tick_momentum_turn
        # branch in the main trading loop and the RECOVERY-TURN
        # CONFIRMATION STATE comment in the initial `state` dict for why
        # this flipped from "needs 2 silent wins" to "needs 1 silent loss".
        # Records whether THIS silent trade came back a LOSS — a DRAW
        # counts as not-a-loss here (no clean evidence either way). Either
        # way, clearing tm_confirm_pending lets that turn fire (silently or
        # for real) again next time it comes up.
        if t["strategy"] == "tick_momentum_confirm":
            state.setdefault("tm_confirm_last_loss", {})[asset_name] = (outcome == "LOSS")
            state.setdefault("tm_confirm_pending", {})[asset_name] = False
    state["shadow_trades"] = still_pending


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


RECONNECT_COOLDOWN_SEC = 5  # No new order within this many seconds of a reconnect —
                             # see rebuild_connection()'s "reconnected_at" stamp for why:
                             # a freshly reconnected client can report connected=True
                             # before the broker-side session is genuinely settled, and
                             # that's the likeliest window for an order to get a local
                             # "success" that never actually registers on PocketOption's
                             # own page (which is exactly what prompted this).


async def place_new_order(asset, stake, direction, meta=None):
    """An unblocked, production-grade execution hand.

    Launches a dedicated background watchdog for the trade outcome so the main
    loop can continue running.
    """
    global state

    # 1. Structural activity guardrail
    if state.get("is_paused") or not state.get("is_running"):
        return "BLOCKED"

    # 1b. RECONNECT COOLDOWN — refuse to fire right after the connection
    # just came back up, until it's had a few seconds to actually settle.
    since_reconnect = time.time() - state.get("reconnected_at", 0)
    if since_reconnect < RECONNECT_COOLDOWN_SEC:
        wait_left = RECONNECT_COOLDOWN_SEC - since_reconnect
        logging.info(f"⏳ RECONNECT COOLDOWN: holding off {wait_left:.1f}s more before trading on this freshly reconnected session.")
        return "RECONNECT_COOLDOWN"

    target_asset = format_asset(asset)
    api_dir = "call" if str(direction).lower() in ["call", "buy", "up"] else "put"
    
    try:
        # 2. Extract account snapshot — prefers the background-refreshed
        # cache (see balance_refresher()) so this doesn't cost its own live
        # network round-trip right as a signal is about to become an order;
        # that round-trip was real, measurable delay sitting directly
        # between the signal firing and the order landing. Falls back to a
        # fresh live fetch only if the cache is missing or has gone stale
        # (BALANCE_CACHE_MAX_AGE_SEC), so the real-funds guardrail right
        # below is never trusting data older than that either way.
        cache_age = time.time() - state.get("cached_balance_time", 0)
        if state.get("cached_balance") is not None and cache_age <= BALANCE_CACHE_MAX_AGE_SEC:
            state["pre_trade_balance"] = state["cached_balance"]
        else:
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
                                        "Change EXP (S) to an expiry this asset allows.",
                    "IncorrectOpenTime": "The order landed too close to this short expiry's own tick boundary — "
                                         "a timing issue, not a sign the asset stopped being tradable. See "
                                         "balance_refresher()/the cached-balance read in place_new_order() for "
                                         "the fix aimed at this (skips the live balance round-trip that was "
                                         "adding to the delay between the signal and the order being sent)."
                    }.get(code, "")

            # IncorrectExpTime is deterministic, not transient — this exact
            # asset+duration combo will be refused every single time, so
            # there's no point burning 2 more attempts (and the 3-strikes
            # full-stop below) to rediscover that. Added 2026-12-29 after
            # seeing this exact refusal during Joe's test run, right after
            # an auto-switch landed on an asset that doesn't offer the
            # configured expiry.
            if code == "IncorrectExpTime":
                state.setdefault("known_bad_expiry", set()).add((target_asset, state.get("duration")))
                state["is_trading"] = False
                pause_msg = (f"⏸️ {target_asset} doesn't offer a {state.get('duration')}s expiry — "
                             f"paused instead of repeating a refusal that won't change. If auto-switch "
                             f"is on, it'll now skip this asset+expiry combo and try another asset; "
                             f"otherwise, change EXP (S) or the active asset, then resume.")
                logging.warning(f"⏸️ {pause_msg}")
                state["alerts"].append(pause_msg)
                state["last_refusal"] = {
                    "time": time.time(), "code": code, "hint": hint,
                    "count": state.get("refusals_in_row", 0), "asset": target_asset
                }
                state["is_paused"] = True
                status_log.info(f"Paused: {target_asset} doesn't support this expiry")
                return "REFUSED"

            state["refusals_in_row"] = state.get("refusals_in_row", 0) + 1
            logging.error(f"🚫 ORDER REFUSED BY POCKETOPTION: {code} | {target_asset} | ${stake:.2f}. {hint} "
                          f"(no trade was placed; ladder unchanged; refusal {state['refusals_in_row']} in a row)")
            state["is_trading"] = False
            log_activity(f"ORDER REFUSED ({state['refusals_in_row']}/3): {code} on {target_asset}", category="refusal", asset=target_asset)
            # Visible on the panel from the 1st refusal, not just the 3rd —
            # this is its own dedicated field (not the alerts[] popup list,
            # since a popup for every single refusal would be too noisy and
            # isn't what was asked for). The content script shows/clears this
            # as a small banner; it's cleared below on the next successful
            # placement, and on every fresh SYNC.
            state["last_refusal"] = {
                "time": time.time(), "code": code, "hint": hint,
                "count": state["refusals_in_row"], "asset": target_asset
            }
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
        state["last_refusal"] = None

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
                           "trade_id": trade_id, "outcome": "DRAW", "net_profit": 0,
                           "post_entry_agree": _post_entry_agreement(
                               meta.get("asset"), meta.get("direction"),
                               meta.get("entry_time"), meta.get("raw_bar0_close"))})
            # Draw: leave consecutive_losses unchanged, don't reset it
        elif "win" in status_str or raw_payout > stake:
            state["last_raw_payout"] = raw_payout if raw_payout > stake else (raw_payout + stake)
            # Stake was already deducted when trade fired. Add back the full
            # payout (stake + profit), not just the profit portion.
            state["daily_profit"] += state["last_raw_payout"]
            net = state["last_raw_payout"] - stake
            logging.info(f"💰 CONTRACT RESOLVED [WIN] | ID: {trade_id} | Net: +${net:.2f}")
            status_log.info("Trade won")
            log_activity(f"WIN on {meta.get('asset', state.get('active_asset'))} — net +${net:.2f}",
                         category="trade", asset=meta.get('asset', state.get('active_asset')), cycle=state.get("trade_cycle_id", 0))
            _update_asset_stats("wins")
            log_trade_csv({**meta, "timestamp": time.time(), "stake": stake,
                           "trade_id": trade_id, "outcome": "WIN", "net_profit": net,
                           "post_entry_agree": _post_entry_agreement(
                               meta.get("asset"), meta.get("direction"),
                               meta.get("entry_time"), meta.get("raw_bar0_close"))})
            state["current_step"] = 0
            state["consecutive_losses"] = 0   # reset streak on win
            state["trade_cycle_id"] = state.get("trade_cycle_id", 0) + 1
            smart_stake_on_reset_win()
            _reset_recovery_turn_state(meta.get("asset", state.get("active_asset")))
        else:
            # Stake already deducted when trade fired — do NOT deduct again here.
            # Only increment the step and streak counters.
            state["current_step"] += 1
            state["consecutive_losses"] = state.get("consecutive_losses", 0) + 1
            state["smart_stake_cycle_loss"] = state.get("smart_stake_cycle_loss", 0.0) + stake
            logging.info(f"📉 CONTRACT RESOLVED [LOSS] | ID: {trade_id} | Net: -${stake:.2f} | Now on Step {state['current_step']} | Streak: {state['consecutive_losses']}")
            status_log.info("Trade lost")
            log_activity(f"LOSS on {meta.get('asset', state.get('active_asset'))} — now Step {state['current_step']} (streak {state['consecutive_losses']})",
                         category="trade", asset=meta.get('asset', state.get('active_asset')), cycle=state.get("trade_cycle_id", 0))
            _update_asset_stats("losses")
            log_trade_csv({**meta, "timestamp": time.time(), "stake": stake,
                           "trade_id": trade_id, "outcome": "LOSS", "net_profit": -stake,
                           "post_entry_agree": _post_entry_agreement(
                               meta.get("asset"), meta.get("direction"),
                               meta.get("entry_time"), meta.get("raw_bar0_close"))})
            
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
                log_activity(f"WIN on {asset_name or state.get('active_asset')} — net +${profit_delta:.2f}",
                             category="trade", asset=asset_name, cycle=state.get("trade_cycle_id", 0))
                state["current_step"] = 0
                state["consecutive_losses"] = 0
                state["trade_cycle_id"] = state.get("trade_cycle_id", 0) + 1
                smart_stake_on_reset_win()
                _reset_recovery_turn_state(asset_name or state.get("active_asset"))
                if asset_name:
                    state.setdefault("asset_stats", {}).setdefault(asset_name, {"wins":0,"losses":0,"draws":0})["wins"] = \
                        state["asset_stats"][asset_name].get("wins",0) + 1
            else:
                state["daily_profit"] -= stake
                state["current_step"] += 1
                state["consecutive_losses"] = state.get("consecutive_losses", 0) + 1
                state["smart_stake_cycle_loss"] = state.get("smart_stake_cycle_loss", 0.0) + stake
                logging.info(f"📉 FALLBACK DETECTED: [LOSS] for ID {trade_id} | Net: -${stake:.2f} | Now on Step {state['current_step']} | Streak: {state['consecutive_losses']}")
                status_log.info("Trade lost")
                log_activity(f"LOSS on {asset_name or state.get('active_asset')} — now Step {state['current_step']} (streak {state['consecutive_losses']})",
                             category="trade", asset=asset_name, cycle=state.get("trade_cycle_id", 0))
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

        # SMART STAKE SETUP GATE — if the toggle is on but Affirm hasn't
        # actually locked in valid numbers yet, the bot must NOT trade at
        # all. Without this, a fresh SYNC with the toggle on would otherwise
        # fall straight through to the plain multiplier-chain stake
        # computation (using whatever Base Stake/multipliers were already
        # sitting in those boxes) and could start firing real trades before
        # the questionnaire is even filled in, let alone Affirmed. Held here
        # until smart_stake_affirmed is True (or the toggle is turned off).
        smart_stake_awaiting_setup = state.get("smart_stake_enabled") and not state.get("smart_stake_affirmed")

        if (state.get("is_running") and
            not state.get("is_paused") and
            not smart_stake_awaiting_setup and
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
                    if not state.get("_payout_pause_logged"):
                        log_activity(f"PAUSED on {asset_str} — payout {checked_payout}% below your {min_payout}% minimum", category="pause_state", asset=asset_str)
                        state["_payout_pause_logged"] = True
                    await asyncio.sleep(1)
                    continue
                state["_payout_pause_logged"] = False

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

                        # Data point for the Friday weekend-close estimate: if this
                        # is a real (non-OTC) pair failing to subscribe on a Friday,
                        # log the exact UTC moment — this is how "~21:00 UTC" gets
                        # confirmed or corrected across more Fridays, instead of
                        # staying a one-off guess from a single observed log.
                        if datetime.datetime.utcnow().weekday() == 4 and "_otc" not in asset_str.lower():
                            closure_msg = (f"🗒️ REAL PAIR CLOSURE OBSERVED: {asset_str} failed to subscribe "
                                           f"on a Friday at {datetime.datetime.utcnow().strftime('%H:%M:%S')} UTC — "
                                           f"likely the weekend close.")
                            logging.warning(closure_msg)
                            log_activity(closure_msg, category="misc", asset=asset_str)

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
                    smart_active = state.get("smart_stake_enabled") and state.get("smart_stake_affirmed")

                    if smart_active:
                        # --- SMART STAKE STAKE COMPUTATION ---
                        ss_levels = state["smart_stake_levels"]
                        ss_step = state["current_step"]

                        if ss_step >= ss_levels:
                            state["is_running"] = False
                            alert_msg = (f"🛑 MAX LEVELS REACHED (Smart Stake): Lost on Step {ss_step}. "
                                         f"All {ss_levels} levels used. Bot stopped.")
                            state["alerts"].append(alert_msg)
                            logging.warning(alert_msg)
                            status_log.info("Stopped: Smart Stake levels exhausted")
                            await asyncio.sleep(1)
                            continue

                        ss_base = state["smart_stake_locked_base"]
                        ss_min_payout = state["smart_stake_locked_min_payout"]
                        ss_offsets = state.get("smart_stake_offsets", [])

                        if ss_step == 0:
                            stake = round(ss_base, 2)
                            ss_stakes_preview, _ = smart_stake_worst_case(ss_base, ss_levels, ss_offsets, ss_min_payout)
                        elif state["smart_stake_mode"] == "FIXED":
                            ss_stakes_preview, _ = smart_stake_worst_case(ss_base, ss_levels, ss_offsets, ss_min_payout)
                            stake = ss_stakes_preview[ss_step]
                        else:
                            # LIVE LADDER: recalculated per trade, using the real live
                            # payout right now (never below the locked Minimum Payout,
                            # since auto-switch never lets live payout fall under it —
                            # that's what makes this always <= the worst-case ceiling).
                            live_payout = max(float(checked_payout), float(ss_min_payout))
                            prior_loss = state.get("smart_stake_cycle_loss", 0.0)
                            idx = ss_step - 1
                            ss_standard_pct, _ = smart_stake_curve_for_levels(ss_levels)
                            target_pct = ss_standard_pct[idx] + (ss_offsets[idx] if idx < len(ss_offsets) else 0.0)
                            target_pct = max(target_pct, -99.0)
                            stake = round((prior_loss * (1.0 + target_pct / 100.0)) / (live_payout / 100.0), 2)
                            # Deeper, not-yet-reached steps stay on the safe
                            # ceiling (their payout is unknown and unknowable
                            # yet) — but THIS step (the one about to fire) is
                            # swapped in with the live-adjusted number, so the
                            # box showing it updates live as payout moves:
                            # higher live payout -> less money needed -> a
                            # smaller ratio here, and nothing changes at all
                            # if payout hasn't moved. Only the current/next
                            # boxes are affected by this swap (current is the
                            # ratio INTO this step; next is the ratio OUT of
                            # it, which shifts a little too since its
                            # denominator just changed) — every step beyond
                            # that is still ceiling-to-ceiling, untouched.
                            ss_stakes_preview, _ = smart_stake_worst_case(ss_base, ss_levels, ss_offsets, ss_min_payout)
                            if ss_step < len(ss_stakes_preview):
                                ss_stakes_preview[ss_step] = stake

                        state["smart_stake_stakes"] = ss_stakes_preview
                        state["multipliers"] = smart_stake_display_multipliers(ss_levels, ss_stakes_preview)

                    elif state["current_step"] == 0:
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

                    # --- STAKE RANGE GUARD ($1 min / $20,000 max) ---
                    # Base Stake was already checked at SYNC, but a deep
                    # martingale ladder can still climb past PocketOption's
                    # own ceiling (or, with an odd fractional multiplier,
                    # round down under the floor) — checked fresh on every
                    # computed step so a trade is never sent that PocketOption
                    # would refuse anyway.
                    if not (MIN_STAKE <= stake <= MAX_STAKE):
                        state["is_running"] = False
                        alert_msg = (f"🛑 STOPPED: Step {state['current_step'] + 1}'s stake (${stake:.2f}) "
                                     f"falls outside PocketOption's ${MIN_STAKE:.0f}-${MAX_STAKE:,.0f} allowed "
                                     f"range. Adjust Base Stake or the multipliers so no step goes past that.")
                        state["alerts"].append(alert_msg)
                        logging.warning(alert_msg)
                        status_log.info(f"Stopped: stake ${stake:.2f} outside ${MIN_STAKE:.0f}-${MAX_STAKE:,.0f} range")
                        await asyncio.sleep(1)
                        continue

                    state["current_stake"] = stake

                    # -----------------------------------------------------------
                    # REMOVED (2027-01-01): the old 3-LOSS PAUSE (after 3
                    # consecutive losses, sleep 60s then resume at the same
                    # step, no reset). Dropped per Dan's reasoning: every one
                    # of these pauses landed immediately before vol_squeeze's
                    # own turn (steps 3/6/9/12/15/18/21 — both the pause's
                    # period and vol_squeeze's rotation slot are period-3 and
                    # start in phase), and vol_squeeze already gates itself
                    # with its own persistence+decisiveness filter. The flat
                    # 60s delay was stacked in front of a turn that already
                    # has its own, stricter wait built in, so it added a
                    # delay without adding protection beyond what vol_squeeze
                    # already does on its own.
                    #
                    # "consecutive_losses" itself is left exactly as before —
                    # still incremented on every loss, still reset on every
                    # win, still logged — only the >=3 pause action is gone,
                    # so existing streak logging/analysis is unaffected.
                    # -----------------------------------------------------------

                    in_cooldown = (current_time - state.get("last_trade_time", 0)) <= 15

                    # -----------------------------------------------------------
                    # ENTRY CHECK — Heikin-Ashi two-bar continuation on the
                    # trade timeframe. Still only the single active
                    # asset/timeframe. Tracks the start-time of the last bar
                    # already evaluated, so a closed bar is only ever checked
                    # once — but if the pattern is still true on the NEXT
                    # closed bar (a genuinely new event), it fires again.
                    #
                    # REMOVED (2026-12-30): the higher-timeframe confirmation
                    # gate (get_htf_bias() / "agree"/"disagree"/
                    # "insufficient_data"). Checked against 2,016 live
                    # main-turn trades and it had reported "agree" on every
                    # single one — zero disagreements, ever — so it had never
                    # actually filtered out a single trade in practice.
                    # Removing it changes nothing about what fires; it was
                    # dead weight. get_htf_bias() itself is left defined
                    # (still harmless, just unused) rather than deleted, in
                    # case it's wanted again later.
                    # -----------------------------------------------------------
                    if not in_cooldown and not state.get("is_paused"):
                        # --- 3-WAY TURN-BASED HAND-OFF (updated 2026-12-31) ---
                        # Steps 0 and 1 (the first trade of a cycle, and the
                        # first recovery attempt after just one loss) are
                        # ALWAYS the real HA two-bar strategy, exactly as
                        # before. From step 2 onward (two losses deep this
                        # cycle), the real strategy, tick_momentum, and
                        # vol_squeeze take turns one at a time in a 3-way
                        # rotation instead of all being eligible every step:
                        # tick_momentum on step 2, vol_squeeze on step 3, the
                        # real strategy on step 4, tick_momentum on step 5,
                        # and so on — by (step - 2) % 3. Whichever one ISN'T
                        # on is completely skipped that step, even if it also
                        # has a signal — this is turn-taking, not a fallback.
                        #
                        # CHANGED (2026-12-31): wick_rejection no longer has
                        # its own rotation slot — vol_squeeze (persistence +
                        # decisiveness filtered, see
                        # shadow_check_vol_squeeze_filtered()) took its place,
                        # after forward-test data showed plain wick_rejection
                        # underperforming both the real strategy and
                        # tick_momentum on its own turn. wick_rejection itself
                        # wasn't dropped — it's now blended directly into the
                        # real strategy's own turn instead (see the `else`
                        # branch below) rather than getting a standalone slot.
                        step = state["current_step"]
                        turn_idx = (step - 2) % 3 if step >= 2 else None
                        tick_momentum_turn = turn_idx == 0
                        vol_squeeze_turn = turn_idx == 1
                        # turn_idx == 2, or step < 2, falls through to the
                        # real strategy's turn below.

                        signal = None
                        htf_bias = None
                        htf_agreement = "n/a"

                        if tick_momentum_turn:
                            # tick_momentum's turn. CHANGED (2026-12-31): the
                            # FIRST time this turn comes up in the current
                            # recovery chain, it still fires directly off its
                            # latest shadow read, exactly as before. Every
                            # time it comes back around again in that SAME
                            # chain, it now has to prove itself first: it
                            # fires silently (a virtual trade, no money).
                            #
                            # CHANGED (2027-01-02): previously needed
                            # TM_CONFIRM_STREAK_NEEDED (2) consecutive silent
                            # WINS before going live. Checked against 109
                            # real tick_momentum(+confirm) shadow trades in
                            # sequence — winning did NOT predict winning
                            # again (45.1% win rate after 1 prior win, 45.5%
                            # after 2, both below the 51.0% baseline; 22.2%
                            # after 3), while LOSING did (57.4% after 1 prior
                            # loss, 60.0% after 2). So this now goes live the
                            # very next turn after a single silent LOSS
                            # (tm_confirm_last_loss), instead of after two
                            # silent wins — still sits out and keeps retrying
                            # silently for as long as its silent reads keep
                            # winning, just waiting for the opposite outcome
                            # now. See _shadow_resolve_due()'s confirmation
                            # bookkeeping and _reset_recovery_turn_state().
                            tm_turn_count = state.setdefault("tm_chain_turn_count", {})
                            tm = state.get("shadow_tick_momentum_last", {}).get(asset_str)
                            tm_fresh = (tm and not tm.get("used")
                                        and (time.time() - tm.get("wall_time", 0)) <= RECOVERY_TICK_MOMENTUM_MAX_AGE)

                            if tm_turn_count.get(asset_str, 0) == 0:
                                # First time this chain — direct fire, exactly as before.
                                if tm_fresh:
                                    signal = tm["direction"]
                                    htf_agreement = "recovery:tick_momentum"
                                    tm["used"] = True
                                    tm_turn_count[asset_str] = 1
                                    logging.info(
                                        f"🔁 TURN: tick_momentum's turn on {asset_str}, Step {step + 1} "
                                        f"— using its last read ({signal.upper()})."
                                    )
                            elif state.get("tm_confirm_pending", {}).get(asset_str):
                                pass  # a silent confirmation trade is still awaiting resolution — wait
                            elif tm_fresh:
                                last_loss = state.get("tm_confirm_last_loss", {}).get(asset_str, False)
                                if last_loss:
                                    signal = tm["direction"]
                                    htf_agreement = "recovery:tick_momentum"
                                    tm["used"] = True
                                    state.setdefault("tm_confirm_last_loss", {})[asset_str] = False
                                    tm_turn_count[asset_str] = tm_turn_count.get(asset_str, 0) + 1
                                    logging.info(
                                        f"🔁 TURN: tick_momentum's turn on {asset_str}, Step {step + 1} "
                                        f"— prior silent confirm came back a LOSS, firing live ({signal.upper()})."
                                    )
                                else:
                                    tm["used"] = True
                                    entry_tf_state = state.get("bar_tracker", {}).get(asset_str) or {}
                                    entry_closed = entry_tf_state.get("closed") or []
                                    if entry_closed:
                                        state.setdefault("tm_confirm_pending", {})[asset_str] = True
                                        # FIXED (2027-01-01): was time.time() — the machine's own
                                        # wall clock — while _shadow_resolve_due() resolves trades
                                        # against tick_time, the BROKER's own clock off the live tick
                                        # feed (see on_live_tick()). Every other timestamp in this
                                        # engine (bar tracking, session-pattern logging, the other
                                        # shadow strategies) is built from tick_time, never
                                        # time.time(), for exactly this reason. Mixing the two here
                                        # meant that whenever the machine's clock and the broker's
                                        # reported time drifted apart, this confirmation trade's
                                        # expiry_time got stamped in the wrong clock entirely — so it
                                        # could sit "pending" for however long it took the broker's
                                        # own tick_time to catch up to that mistaken expiry, instead
                                        # of resolving in ~duration seconds like it should (this is
                                        # what produced the ~2-hour-stuck confirmations Dan caught in
                                        # the 2027-01-01 afternoon run). Using the latest closed
                                        # bar's own start time (broker-aligned, same clock
                                        # _advance_bar_tracker() uses) instead keeps this trade's
                                        # entry/expiry on the SAME clock as the resolution check.
                                        entry_tf = entry_tf_state.get("tf", chart_tf)
                                        broker_entry_time = entry_closed[-1]["start"] + entry_tf
                                        _shadow_fire("tick_momentum_confirm", asset_str, tm["direction"],
                                                     entry_closed[-1]["close"], broker_entry_time,
                                                     state.get("duration", chart_tf))
                                        logging.info(
                                            f"🔁 TURN: tick_momentum's turn on {asset_str}, Step {step + 1} "
                                            f"— no silent loss to confirm against yet, firing silently instead of live."
                                        )
                        elif vol_squeeze_turn:
                            # vol_squeeze's turn (replaced wick_rejection,
                            # 2026-12-31) — persistence + decisiveness
                            # filtered, reading off the last CLOSED raw bar
                            # for this asset (same basis shadow_check_vol_
                            # squeeze always used), via
                            # shadow_check_vol_squeeze_filtered(). Own
                            # closed-bar gate (last_processed_bar_vol), kept
                            # separate from last_processed_bar so this turn
                            # and the real strategy's turn can never skip
                            # each other's bar.
                            vol_tf_state = state.get("bar_tracker", {}).get(asset_str)
                            vol_closed_list = (vol_tf_state or {}).get("closed") or []
                            # Need >=2 closed bars, not just 1 — the downstream
                            # `if signal:` block below (shared by all three
                            # turns) unconditionally reads ha_closed[-2]/
                            # closed[-2] for trade_meta logging.
                            if len(vol_closed_list) >= 2:
                                vol_bar0 = vol_closed_list[-1]
                                vol_bar0_start = vol_bar0.get("start")
                                last_seen_vol = state["last_processed_bar_vol"].get(asset_str)
                                if vol_bar0_start is not None and vol_bar0_start != last_seen_vol:
                                    state["last_processed_bar_vol"][asset_str] = vol_bar0_start
                                    vol_signal = shadow_check_vol_squeeze_filtered(asset_str, vol_bar0)
                                    if vol_signal:
                                        signal = vol_signal
                                        htf_agreement = "recovery:vol_squeeze"
                                        logging.info(
                                            f"🔁 TURN: vol_squeeze's turn on {asset_str}, Step {step + 1} "
                                            f"— signal {signal.upper()} (persistence+decisiveness filtered)."
                                        )
                        else:
                            # The real strategy's turn (steps 0, 1, and every
                            # third step from 4 onward). Steps 0-1 stay
                            # exactly as before — plain HA two-bar pattern, no
                            # blend.
                            #
                            # CHANGED (2026-12-31): from step 4 onward, this
                            # turn is now BLENDED with wick_rejection, which
                            # reads that same just-closed bar0 HA bar for an
                            # exhaustion/reversal read, in two roles: VETO —
                            # if HA calls a continuation one way but bar0
                            # itself shows a wick-rejection pattern pointing
                            # the OPPOSITE way, that bar didn't actually
                            # support a clean continuation, so it's skipped;
                            # FALLBACK — if HA has no continuation pattern at
                            # all this bar, but wick_rejection fires on that
                            # same bar0, take that instead, catching reversal
                            # setups HA's continuation-only logic can't see on
                            # its own.
                            raw_signal, bar0_start = check_bar_pattern_ha(asset_str)
                            last_seen = state["last_processed_bar"].get(asset_str)

                            if bar0_start is not None and bar0_start != last_seen:
                                state["last_processed_bar"][asset_str] = bar0_start

                                # DECEL-RATIO GATE (added 2027-01-02): checked
                                # against 330 live main-turn trades, split by
                                # bar0_decel_ratio quartile — win rate ran
                                # 45.7% / 41.9% / 49.3% / 56.8% from lowest to
                                # highest quartile, and bars where decel_ratio
                                # landed exactly on 0 (the degenerate
                                # first_half_move==0 case in
                                # _compute_tick_stats(), not a meaningful
                                # "neutral" read) won only 33.3% (n=21, but
                                # consistent with the rest of the gradient).
                                # decel_ratio>0 means bar0's second half moved
                                # the SAME direction as its first half — a
                                # clean, non-reversing continuation bar, which
                                # is exactly the shape the HA pattern is
                                # supposed to be catching. decel_ratio<=0
                                # (negative = reversed mid-bar, or exactly 0 =
                                # the degenerate case) no longer fires, on
                                # EITHER of the real strategy's two turns
                                # (step<2 plain, or turn_idx==2 blend below) —
                                # this is a shared gate, not per-asset (Dan:
                                # "don't separate assets here").
                                raw_bar0_for_gate = (state.get("bar_tracker", {}).get(asset_str) or {}).get("closed") or []
                                decel_ratio0 = (
                                    (raw_bar0_for_gate[-1].get("tick_stats", {}) or {}).get("decel_ratio", 0.0)
                                    if raw_bar0_for_gate else 0.0
                                )
                                decel_ok = decel_ratio0 > 0

                                if not decel_ok and raw_signal:
                                    logging.info(
                                        f"🚧 DECEL GATE: HA said {raw_signal.upper()} on {asset_str} but bar0_decel_ratio "
                                        f"({decel_ratio0}) <= 0 — skipping, bar didn't close cleanly enough."
                                    )

                                if step < 2:
                                    if raw_signal and decel_ok:
                                        signal = raw_signal
                                        htf_agreement = "n/a"
                                else:
                                    # CHANGED (2027-01-02): reads the RAW closed bar now, not the
                                    # Heikin-Ashi one. Checked against live data — the HA bar's own
                                    # smoothing (each bar's open/close averaged against the prior
                                    # bar) compresses exactly the small-body/long-wick shape this
                                    # check is looking for, so it was firing on only 13.4% of bars.
                                    # The same check against the raw bar fires on 21.5% — same
                                    # pattern definition, just read off data that hasn't been
                                    # smoothed away. This was the reason the blend had gone 0-for-4
                                    # live (always "n/a", HA alone, nothing to veto or add).
                                    raw_closed_list = (state.get("bar_tracker", {}).get(asset_str) or {}).get("closed") or []
                                    wick_dir = shadow_check_wick_rejection(raw_closed_list[-1]) if raw_closed_list else None
                                    if raw_signal and decel_ok:
                                        if wick_dir and wick_dir != raw_signal:
                                            logging.info(
                                                f"🧩 BLEND: HA said {raw_signal.upper()} on {asset_str} but bar0 shows a "
                                                f"wick_rejection pointing {wick_dir.upper()} — skipping, bar didn't confirm."
                                            )
                                        else:
                                            signal = raw_signal
                                            htf_agreement = "blend:ha+wick_agree" if wick_dir else "n/a"
                                    elif wick_dir:
                                        signal = wick_dir
                                        htf_agreement = "blend:wick_fallback"
                                        logging.info(
                                            f"🧩 BLEND: HA silent on {asset_str}, bar0 wick_rejection fired {wick_dir.upper()} — using it."
                                        )

                        if signal:
                            tf_state = state["bar_tracker"][asset_str]
                            ha_bar0, ha_bar1 = tf_state["ha_closed"][-1], tf_state["ha_closed"][-2]
                            raw_bar0, raw_bar1 = tf_state["closed"][-1], tf_state["closed"][-2]

                            state["last_trade_time"] = current_time
                            state["is_trading"] = True

                            # Step-4 direction override added 2026-12-25 has been
                            # reversed as requested on 2026-12-26 — every step,
                            # including step 4, now trades the normal signal again.
                            executed_signal = signal

                            logging.info(f"🎯 SIGNAL: {signal.upper()} | {chart_tf}s HA bar (HTF {htf_agreement}) | {state.get('duration', chart_tf)}s expiry | Level: {state['current_step'] + 1} | Stake: ${stake}")
                            log_activity(f"TRADE FIRED: {executed_signal.upper()} on {asset_str} — Step {state['current_step'] + 1}, ${stake}", category="trade", asset=asset_str, cycle=state.get("trade_cycle_id", 0))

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

                            # Shadow "hidden number" leading-indicator logging — see the
                            # comment block above HTF_MULTIPLIER for what each one is.
                            # None of these gate this trade either.
                            tick_stats0 = raw_bar0.get("tick_stats", {}) or {}
                            payout_now, payout_trend_30s = get_payout_trend(asset_str)
                            streak_len, streak_dir = get_ha_streak(asset_str)
                            asset_tradable, asset_expirations, asset_type = get_asset_tradability_info(asset_str)
                            duration_allowed = (
                                (state.get("duration") in asset_expirations) if asset_expirations else ""
                            )
                            if asset_tradable is not None and not asset_tradable:
                                logging.warning(
                                    f"⚠️ ASSET-INFO: broker reports {asset_str} as NOT tradable right now "
                                    f"(signal still fired — observation only, not gated)."
                                )

                            trade_meta = {
                                "asset": asset_str, "timeframe": chart_tf, "direction": executed_signal,
                                "step": state["current_step"],
                                # Heikin-Ashi bars — what the entry signal is actually based on now.
                                "bar0_open": ha_bar0["open"], "bar0_high": ha_bar0["high"],
                                "bar0_low": ha_bar0["low"],   "bar0_close": ha_bar0["close"],
                                "bar1_open": ha_bar1["open"], "bar1_high": ha_bar1["high"],
                                "bar1_low": ha_bar1["low"],   "bar1_close": ha_bar1["close"],
                                # Raw OHLC bars — kept alongside for comparison against the old approach.
                                "raw_bar0_open": raw_bar0["open"], "raw_bar0_high": raw_bar0["high"],
                                "raw_bar0_low": raw_bar0["low"],   "raw_bar0_close": raw_bar0["close"],
                                "raw_bar1_open": raw_bar1["open"], "raw_bar1_high": raw_bar1["high"],
                                "raw_bar1_low": raw_bar1["low"],   "raw_bar1_close": raw_bar1["close"],
                                # Multi-timeframe confirmation detail.
                                "htf_seconds": _htf_seconds_for(chart_tf),
                                "htf_bias": htf_bias or "",
                                "htf_agreement": htf_agreement,
                                **corr_result,
                                # --- Shadow leading-indicator fields (added 2026-12-23) ---
                                "bar0_body_ratio": _body_ratio(ha_bar0),
                                "bar1_body_ratio": _body_ratio(ha_bar1),
                                "bar0_tick_count": tick_stats0.get("tick_count", 0),
                                "bar0_decel_ratio": tick_stats0.get("decel_ratio", 0.0),
                                "bar0_reversal_count": tick_stats0.get("reversal_count", 0),
                                "payout_now": payout_now if payout_now is not None else "",
                                "payout_trend_30s": payout_trend_30s if payout_trend_30s is not None else "",
                                "streak_len": streak_len,
                                "streak_dir": streak_dir or "",
                                "bar0_vol_regime_ratio": (
                                    raw_bar0.get("vol_regime_ratio")
                                    if raw_bar0.get("vol_regime_ratio") is not None else ""
                                ),
                                # --- Asset-info fields (added 2026-12-24) ---
                                "asset_tradable": "" if asset_tradable is None else asset_tradable,
                                "asset_type": asset_type or "",
                                "asset_allowed_expiries": (
                                    ",".join(str(x) for x in asset_expirations) if asset_expirations else ""
                                ),
                                "duration_allowed": duration_allowed,
                                # --- Early-tick agreement (added 2027-01-02) ---
                                # Computed now, at signal/entry time (not at resolution
                                # time, where this dict gets spread into the final
                                # logged row) — same broker-aligned "now" anchor as the
                                # tick_momentum_confirm clock fix (the latest closed raw
                                # bar's own start+tf), never time.time(), so this stays
                                # on the same clock _early_tick_agreement()'s tick buffer
                                # is built from.
                                "early_tick_agree": _early_tick_agreement(
                                    asset_str, executed_signal, raw_bar0["start"] + chart_tf
                                ),
                                # --- Post-entry agreement (added 2027-01-02, per Dan) ---
                                # Stored here at signal/entry time so it survives through
                                # to resolution (this dict gets spread into the final
                                # logged row via **meta) — the actual POST_ENTRY check
                                # itself can't run yet at this point (the 3 seconds it
                                # needs haven't happened), so only the broker-aligned
                                # entry_time gets recorded now; _post_entry_agreement()
                                # is called later, at resolution (see the 6
                                # log_trade_csv({**meta, ...}) call sites), once real
                                # tick data exists for entry_time+3s. Same clock as
                                # early_tick_agree's anchor.
                                "entry_time": raw_bar0["start"] + chart_tf,
                            }

                            placed = await place_new_order(asset_str, stake, executed_signal, meta=trade_meta)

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


TAB_LOCK_TIMEOUT_SECONDS = 8   # a tab that hasn't polled in this long is
                                # treated as closed/gone, freeing the lock

async def handle_request(request):
    global state
    try:
        data = await request.json()
        action = data.get('action')

        # --- SINGLE-TAB LOCK --- every PocketOption tab, in any profile, on
        # this whole machine, talks to this one engine — so this is the only
        # place "only one tab drives the bot" can actually be enforced. A tab
        # without a tab_id (an older/different caller) is let through
        # unlocked rather than risk breaking it.
        incoming_tab_id = data.get('tab_id')
        if incoming_tab_id:
            now_ts = time.time()
            active_id = state.get("active_tab_id")
            last_seen = state.get("active_tab_last_seen", 0)
            is_stale = (now_ts - last_seen) > TAB_LOCK_TIMEOUT_SECONDS
            if active_id is None or active_id == incoming_tab_id or is_stale:
                state["active_tab_id"] = incoming_tab_id
                state["active_tab_last_seen"] = now_ts
            else:
                return web.json_response({
                    "locked": True,
                    "message": "ZigZag Sniper is already active on another PocketOption tab or Chrome profile. Close that one to use this tab instead.",
                })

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

            # --- STAKE RANGE VALIDATION ($1 min / $20,000 max) ---
            # PocketOption itself won't accept a stake outside this range, so
            # this is checked once at SYNC (on Base Stake, the floor every
            # ladder step starts from) instead of letting the first order get
            # silently refused later. The ladder's deeper steps are guarded at
            # runtime too — see MIN_STAKE/MAX_STAKE check in strategy_loop().
            requested_base = round(float(data.get('base_amount', 1.0)), 3)
            if requested_base < MIN_STAKE:
                return web.json_response({
                    "status": "error",
                    "message": f"Base Stake (${requested_base:.2f}) is below PocketOption's ${MIN_STAKE:.0f} minimum. Raise it and sync again."
                }, status=400)
            if requested_base > MAX_STAKE:
                return web.json_response({
                    "status": "error",
                    "message": f"Base Stake (${requested_base:.2f}) is above PocketOption's ${MAX_STAKE:,.0f} maximum. Lower it and sync again."
                }, status=400)

            status_log.info("Bot active")
            state.update({
                "active_asset": target_asset,
                "base_amount": round(float(data.get('base_amount', 1.0)), 3),
                "multipliers": data.get('multipliers', [1.0] * 21),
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
                "trade_cycle_id": state.get("trade_cycle_id", 0) + 1,  # Fresh SYNC = a new cycle, ticker starts clean
                "payout": 100,  # Let payout_monitor() take over immediately after WebSocket connects
                "alerts": [],
                "known_bad_expiry": set(),  # Duration (EXP (S)) can change on every fresh SYNC, so a
                                             # combo refused under the old duration isn't necessarily
                                             # still bad under the new one — start clean each session.

                # --- SMART STAKE: toggle state only, reset every SYNC ---
                # The toggle just says whether the questionnaire should
                # appear — it does NOT lock anything in by itself. Locking
                # happens only via the separate SMART_STAKE_AFFIRM action,
                # which is why "affirmed" always starts False on a fresh
                # SYNC even if the toggle is on: Base Stake, Funds to Risk,
                # Levels and Minimum Payout are all re-entered/re-confirmed
                # in the questionnaire before anything is actually locked.
                "smart_stake_enabled": bool(data.get('smart_stake_enabled', False)),
                "smart_stake_affirmed": False,
                "smart_stake_levels": 0,
                "smart_stake_mode": None,
                "smart_stake_profit_mode": None,
                "smart_stake_locked_base": None,
                "smart_stake_locked_funds": None,
                "smart_stake_locked_min_payout": None,
                "smart_stake_offsets": [],
                "smart_stake_stakes": [],
                "smart_stake_cycle_loss": 0.0,
                "smart_stake_trimmed_steps": [],
                "smart_stake_worst_case_total": 0.0,
                "refusals_in_row": 0,
                "last_refusal": None,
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
            state["last_processed_bar_wick"] = {}
            state["last_processed_bar_vol"] = {}
            state["vol_squeeze_persist_count"] = {}
            state["tm_chain_turn_count"] = {}
            state["tm_confirm_last_loss"] = {}
            state["tm_confirm_pending"] = {}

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

                    # --- FUNDS TO RISK vs REAL BALANCE ---
                    # Checked once per SYNC, now that we actually have a
                    # connected client to ask for the real balance. Doesn't
                    # block the session (the per-trade real-funds guardrail
                    # in place_new_order() already refuses any individual
                    # trade the account can't cover) — this is just an
                    # upfront heads-up that the configured Funds to Risk is
                    # already more than the account actually holds.
                    try:
                        acct_info = await client.get_balance()
                        if hasattr(acct_info, 'balance'):
                            real_balance = float(acct_info.balance)
                        elif isinstance(acct_info, dict):
                            real_balance = float(acct_info.get("balance", 0) or acct_info.get("data", {}).get("balance", 0))
                        else:
                            real_balance = float(acct_info)
                        if state.get("funds_to_risk", 0) > real_balance:
                            ftr_msg = (f"⚠️ FUNDS TO RISK (${state['funds_to_risk']:.2f}) is higher than "
                                       f"your actual account balance (${real_balance:.2f}). You can't risk "
                                       f"more than you actually have.")
                            state["alerts"].append(ftr_msg)
                            logging.warning(ftr_msg)
                    except Exception as bal_check_err:
                        logging.debug(f"Funds-to-risk vs balance check skipped: {bal_check_err}")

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

        # --- 1b. SMART STAKE AFFIRM ACTION ---
        # Fired by the questionnaire's Affirm button, AFTER a normal SYNC has
        # already happened (the toggle on its own, set at SYNC, only decides
        # whether the questionnaire appears). Validates and, if everything
        # fits, locks Base Stake, Funds to Risk, Minimum Payout and Levels
        # for the rest of the session — none of these can change again
        # without a fresh SYNC + re-Affirm, same as Base Stake/Funds to
        # Risk/Levels already can't change mid-session without a resync.
        if action == 'SMART_STAKE_AFFIRM':
            if not state.get("smart_stake_enabled"):
                return web.json_response({
                    "status": "error",
                    "message": "Smart Stake isn't turned on — toggle it on and SYNC first."
                }, status=400)

            mode = str(data.get('mode', '')).upper().strip()
            profit_mode = str(data.get('profit_mode', '')).upper().strip() or None

            if mode not in ('FIXED', 'LIVE'):
                return web.json_response({
                    "status": "error",
                    "message": "Choose Fixed Ladder or Live Ladder to continue."
                }, status=400)
            if mode == 'LIVE' and profit_mode not in ('A', 'B'):
                return web.json_response({
                    "status": "error",
                    "message": "Choose whether Live Ladder should strictly use Funds to Risk (Option A) or use profit as it builds (Option B)."
                }, status=400)

            try:
                levels = int(data.get('levels', 0))
            except Exception:
                levels = 0
            try:
                base = round(float(data.get('base_amount', 0)), 3)
            except Exception:
                base = 0.0
            try:
                funds_to_risk = float(data.get('funds_to_risk', 0))
            except Exception:
                funds_to_risk = 0.0
            min_payout = safe_int(data.get('min_payout'), 0)

            # --- VALIDATION: genuinely invalid input first ---
            if levels < SMART_STAKE_MIN_LEVELS or levels > SMART_STAKE_MAX_LEVELS:
                return web.json_response({
                    "status": "error",
                    "message": f"Levels must be between {SMART_STAKE_MIN_LEVELS} and {SMART_STAKE_MAX_LEVELS}."
                }, status=400)
            if base < MIN_STAKE:
                return web.json_response({
                    "status": "error",
                    "message": f"Base Stake (${base:.2f}) is below PocketOption's ${MIN_STAKE:.0f} minimum. Raise Base Stake."
                }, status=400)
            if base > MAX_STAKE:
                return web.json_response({
                    "status": "error",
                    "message": f"Base Stake (${base:.2f}) is above PocketOption's ${MAX_STAKE:,.0f} maximum. Reduce Base Stake."
                }, status=400)
            if funds_to_risk <= 0:
                return web.json_response({
                    "status": "error",
                    "message": "Funds to Risk must be a positive number. Fix Funds to Risk."
                }, status=400)
            if min_payout <= 0 or min_payout >= 100:
                return web.json_response({
                    "status": "error",
                    "message": "Minimum Payout must be a percentage between 1 and 99. Fix Minimum Payout."
                }, status=400)

            # --- VALIDATION: valid numbers, but not enough to work with ---
            if base > funds_to_risk:
                return web.json_response({
                    "status": "error",
                    "message": f"Base Stake (${base:.2f}) alone is already more than Funds to Risk (${funds_to_risk:.2f}). "
                                f"Increase Funds to Risk — it needs to be at least ${base:.2f} just to place Step 1."
                }, status=400)

            offsets, fits = smart_stake_solve_trim(base, levels, min_payout, funds_to_risk)
            if not fits:
                # offsets is already trimmed to every step's maximum cap here (see
                # smart_stake_solve_trim's "maxed out every cap" return) — that's
                # the smallest this ladder can ever be made for this Base Stake /
                # Levels / Minimum Payout combo, so its worst-case total IS the
                # real minimum Funds to Risk needed. Added 2026-12-29 so the user
                # knows the actual number to type in, not just that the current
                # one is too small.
                _, min_funds_needed = smart_stake_worst_case(base, levels, offsets, min_payout)
                return web.json_response({
                    "status": "error",
                    "message": (f"Even with maximum trim, {levels} levels at ${base:.2f} Base Stake don't fit "
                                 f"inside ${funds_to_risk:.2f} Funds to Risk at {min_payout}% Minimum Payout. "
                                 f"You need at least ${min_funds_needed:,.2f} Funds to Risk for these settings "
                                 f"to work — or increase Minimum Payout, reduce Levels, or reduce Base Stake instead.")
                }, status=400)

            stakes, worst_case_total = smart_stake_worst_case(base, levels, offsets, min_payout)

            state["smart_stake_affirmed"] = True
            state["smart_stake_levels"] = levels
            state["smart_stake_mode"] = mode
            state["smart_stake_profit_mode"] = profit_mode if mode == 'LIVE' else None
            state["smart_stake_locked_base"] = base
            state["smart_stake_locked_funds"] = funds_to_risk
            state["smart_stake_locked_min_payout"] = min_payout
            state["smart_stake_offsets"] = offsets
            state["smart_stake_stakes"] = stakes
            state["smart_stake_cycle_loss"] = 0.0
            state["base_amount"] = base
            state["funds_to_risk"] = funds_to_risk
            state["min_payout"] = min_payout
            state["multipliers"] = smart_stake_display_multipliers(levels, stakes)

            trimmed_steps = [i + 1 for i, o in enumerate(offsets) if o < -1e-9]
            state["smart_stake_trimmed_steps"] = trimmed_steps
            state["smart_stake_worst_case_total"] = round(worst_case_total, 2)
            if trimmed_steps:
                log_activity(f"Smart Stake affirmed: {mode}{'/'+profit_mode if profit_mode else ''}, "
                             f"{levels} levels, trimmed steps {trimmed_steps} (worst case ${worst_case_total:.2f})",
                             category="smart_stake")
            else:
                log_activity(f"Smart Stake affirmed: {mode}{'/'+profit_mode if profit_mode else ''}, "
                             f"{levels} levels, no trim needed (worst case ${worst_case_total:.2f})",
                             category="smart_stake")

            return web.json_response({
                "status": "ok",
                "stakes": stakes,
                "multipliers": state["multipliers"],
                "worst_case_total": round(worst_case_total, 2),
                "trimmed_steps": trimmed_steps
            })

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
                # Rolling activity-log ticker data — only sent while the bot is
                # genuinely active and connected (per spec: outside that, the
                # existing one-time alert popups are what's shown instead).
                # Filtered for actual current relevance, not just age — see
                # build_ticker_entries(): a status-type entry (paused/
                # connected/smart-stake) only shows its single latest instance,
                # and anything tagged to an asset you've since switched away
                # from is dropped outright, so a stale payout-pause note about
                # a pair you no longer trade can't keep sitting there just
                # because few newer things have happened since.
                "activity_log": build_ticker_entries(state.get("activity_log", []), state.get("active_asset"), state.get("trade_cycle_id"))
                                if (is_successfully_synced and state.get("is_running")) else [],

                # --- SMART STAKE (for the questionnaire / read-only display) ---
                "smart_stake_enabled": state.get("smart_stake_enabled", False),
                "smart_stake_affirmed": state.get("smart_stake_affirmed", False),
                "smart_stake_levels": state.get("smart_stake_levels", 0),
                "smart_stake_mode": state.get("smart_stake_mode"),
                "smart_stake_profit_mode": state.get("smart_stake_profit_mode"),
                "smart_stake_locked_base": state.get("smart_stake_locked_base"),
                "smart_stake_locked_funds": state.get("smart_stake_locked_funds"),
                "smart_stake_locked_min_payout": state.get("smart_stake_locked_min_payout"),
                "smart_stake_stakes": state.get("smart_stake_stakes", []),
                "smart_stake_trimmed_steps": state.get("smart_stake_trimmed_steps", []),
                "smart_stake_worst_case_total": state.get("smart_stake_worst_case_total", 0.0),
                "multipliers": state.get("multipliers", [1.0] * 21),  # read-only auto-filled ratios while Smart Stake is active
                "last_refusal": state.get("last_refusal"),  # {time, code, hint, count, asset} or None — shown from the 1st refusal, not just the 3rd
                "smart_stake_awaiting_setup": state.get("smart_stake_enabled", False) and not state.get("smart_stake_affirmed", False),  # True = bot is holding, will NOT trade yet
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
            state.get("last_processed_bar_wick", {}).pop(new_asset, None)
            state.get("last_processed_bar_vol", {}).pop(new_asset, None)
            state.get("vol_squeeze_persist_count", {}).pop(new_asset, None)
            _reset_recovery_turn_state(old_asset)
            _reset_recovery_turn_state(new_asset)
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

            # Added 2026-12-29 alongside the IncorrectExpTime pause above —
            # don't accept a candidate PocketOption has already refused this
            # exact expiry on this session. Without this, a low-payout pause
            # could land right back on the same asset+duration combo that
            # just triggered the pause in the first place.
            bad_combo = (new_asset, state.get("duration"))
            if bad_combo in state.get("known_bad_expiry", set()):
                return web.json_response({
                    "status": "error",
                    "message": f"'{new_asset}' already refused a {state.get('duration')}s expiry this "
                               f"session (IncorrectExpTime) — propose a different asset."
                }, status=409)

            if new_asset != old_asset:
                state["active_asset"] = new_asset
                state.get("bar_tracker", {}).pop(new_asset, None)
                state.get("last_processed_bar", {}).pop(new_asset, None)
                state.get("last_processed_bar_wick", {}).pop(new_asset, None)
                state.get("last_processed_bar_vol", {}).pop(new_asset, None)
                state.get("vol_squeeze_persist_count", {}).pop(new_asset, None)
                _reset_recovery_turn_state(old_asset)
                _reset_recovery_turn_state(new_asset)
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
            state["trade_cycle_id"] = state.get("trade_cycle_id", 0) + 1
            return web.json_response({"status": "ok"})

        if action == 'PAUSE':
            state["is_paused"] = True
            state["manual_pause"] = True  # Manual override — auto resume will not clear this
            logging.info(f"⏸️ MANUAL PAUSE: {state.get('active_asset', '?')}")
            status_log.info("Bot paused")
            log_activity(f"PAUSED (manual) on {state.get('active_asset', '?')}", category="pause_state", asset=state.get('active_asset'))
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
            log_activity(f"RESUMED (manual) on {state.get('active_asset', '?')}", category="pause_state", asset=state.get('active_asset'))
            return web.json_response({"status": "ok"})

        if action == 'AUTO_RESUME':
            # Auto RESUME from payout recovery — only works if not manually paused
            if not state.get("manual_pause", False):
                if state.get("is_paused"):
                    logging.info(f"▶️ AUTO-RESUME: {state.get('active_asset', '?')} payout recovered and stable")
                    status_log.info("Resumed: payout recovered")
                    # Ticker fix (2026-12-24): this path never used to touch
                    # the ticker at all, so a "PAUSED — payout X%" line
                    # (from anywhere — manual pause, the trading-loop's own
                    # low-payout check, etc) just sat there forever as the
                    # latest pause_state entry, even once the bot had long
                    # since auto-resumed and was trading fine again. Logging
                    # here, same as manual RESUME does, lets this newer
                    # entry supersede it (pause_state is a STATUS_CATEGORY —
                    # only the latest of each ever shows on the ticker).
                    log_activity(f"RESUMED (payout recovered) on {state.get('active_asset', '?')}",
                                 category="pause_state", asset=state.get('active_asset'))
                state["is_paused"] = False
            return web.json_response({"status": "ok"})

        if action == 'TOGGLE_PAUSE': 
            state["is_paused"] = not state["is_paused"]
            state["manual_pause"] = state["is_paused"]  # Sync manual_pause with toggled state
            logging.info(f"{'⏸️ MANUAL PAUSE' if state['is_paused'] else '▶️ MANUAL RESUME'} (toggle): {state.get('active_asset', '?')}")
            status_log.info("Bot paused" if state["is_paused"] else "Bot active")
            log_activity(f"{'PAUSED' if state['is_paused'] else 'RESUMED'} (manual toggle) on {state.get('active_asset', '?')}", category="pause_state", asset=state.get('active_asset'))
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

# =============================================================================
# ONE-CLICK CHROME LAUNCH (added 2026-12-26) — folds what the separate
# "Start ZigZag Sniper.command"/".bat" scripts used to do directly into the
# engine itself, so there's a single double-clickable file and no terminal
# window at all. See the discussion this replaced for why.
# =============================================================================

def _engine_already_running() -> bool:
    """Quick local check: is something already listening on our own API
    port? Used only to decide whether THIS launch should also open Chrome
    and start the server, or whether another already-running copy is
    already doing both."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        s.connect((LOCAL_ONLY_HOST, ENGINE_PORT))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _own_dir() -> str:
    """The folder the engine executable (or script) itself lives in."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _extension_dir() -> str:
    """Where manifest.json, content_script.js, and ssid_hook.js actually
    live: the 'Extension' subfolder that sits beside the engine executable
    — not the engine's own folder. Falls back to the engine's own folder
    if no such subfolder is found, in case a future build lays files out
    differently."""
    own_dir = _own_dir()
    ext_subdir = os.path.join(own_dir, "Extension")
    if os.path.isfile(os.path.join(ext_subdir, "manifest.json")):
        return ext_subdir
    return own_dir


def _extension_loaded_marker_path() -> str:
    """Where we remember 'has the one-time --load-extension launch already
    been attempted on this machine before' — lives beside the engine
    executable itself (not inside the Extension subfolder), so it's not
    tied to the extension files and survives independently of them."""
    return os.path.join(_own_dir(), ".zigzag_extension_loaded")


def _extension_already_loaded() -> bool:
    return os.path.isfile(_extension_loaded_marker_path())


def _mark_extension_loaded():
    try:
        with open(_extension_loaded_marker_path(), "w") as f:
            f.write("ZigZag Sniper has already run the one-time Chrome extension load on this machine.\n")
    except OSError as e:
        logging.warning(f"⚠️ Could not write the extension-loaded marker ({e}).")


def _chrome_user_data_dir():
    """Where Chrome keeps its real profiles — the actual data a human uses
    day to day, not a throwaway folder we made up."""
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Google/Chrome")
    elif sys.platform.startswith("win"):
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        return os.path.join(local_app_data, "Google", "Chrome", "User Data")
    return None


def _profile_has_pocketoption_cookie(profile_dir: str) -> bool:
    """Checks whether this Chrome profile has ever had a pocketoption.com
    cookie — existence only, never the cookie's actual (encrypted) value.
    That's enough to tell "this profile has logged into PocketOption
    before" without touching anything resembling a credential."""
    for rel in ("Network/Cookies", "Cookies"):
        cookie_path = os.path.join(profile_dir, rel)
        if not os.path.isfile(cookie_path):
            continue
        tmp_copy = None
        try:
            # Chrome often holds a lock on its live Cookies file, so this
            # reads off a throwaway copy rather than the live file directly.
            tmp_fd, tmp_copy = tempfile.mkstemp(suffix=".sqlite")
            os.close(tmp_fd)
            shutil.copy2(cookie_path, tmp_copy)
            conn = sqlite3.connect(tmp_copy)
            try:
                cur = conn.execute(
                    "SELECT COUNT(*) FROM cookies WHERE host_key LIKE '%pocketoption.com%'"
                )
                if cur.fetchone()[0] > 0:
                    return True
            finally:
                conn.close()
        except Exception:
            continue
        finally:
            if tmp_copy and os.path.exists(tmp_copy):
                try:
                    os.remove(tmp_copy)
                except OSError:
                    pass
    return False


def _find_pocketoption_profile_name() -> str:
    """Scans every real Chrome profile on this machine for one that's
    already logged into PocketOption (by cookie existence only — see
    _profile_has_pocketoption_cookie). Falls back to the plain 'Default'
    profile if none is found, or if the scan can't run at all."""
    base = _chrome_user_data_dir()
    if not base or not os.path.isdir(base):
        return "Default"
    try:
        candidates = sorted(
            name for name in os.listdir(base)
            if name == "Default" or name.startswith("Profile ")
        )
    except OSError:
        return "Default"
    for name in candidates:
        if _profile_has_pocketoption_cookie(os.path.join(base, name)):
            logging.info(f"🔎 Found an existing PocketOption login in Chrome profile '{name}' — using it.")
            return name
    logging.info("🔎 No existing PocketOption login found in any Chrome profile — using 'Default'.")
    return "Default"


def _is_chrome_running() -> bool:
    """Is Chrome already open right now? --load-extension (and
    --profile-directory) only take effect when Chrome STARTS fresh — an
    already-running Chrome just ignores them and opens a plain new tab, so
    this is checked first to decide whether to even attempt it."""
    try:
        if sys.platform == "darwin":
            result = subprocess.run(["pgrep", "-x", "Google Chrome"], capture_output=True)
            return result.returncode == 0
        elif sys.platform.startswith("win"):
            result = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq chrome.exe"],
                capture_output=True, text=True,
            )
            return "chrome.exe" in result.stdout.lower()
    except Exception:
        pass
    return False


def _notify_user(message: str, title: str = "ZigZag Sniper"):
    """A native, Chrome-independent popup — used specifically for the
    'Chrome is already open' case, since there's no Chrome page available
    yet to show a message inside. Runs in a background thread on Windows so
    a blocking message box doesn't hold up the rest of engine startup."""
    try:
        if sys.platform == "darwin":
            safe_msg = message.replace('"', '\\"')
            safe_title = title.replace('"', '\\"')
            subprocess.Popen([
                "osascript", "-e",
                f'display dialog "{safe_msg}" with title "{safe_title}" buttons {{"OK"}} default button "OK"'
            ])
        elif sys.platform.startswith("win"):
            import ctypes
            def _show():
                ctypes.windll.user32.MessageBoxW(0, message, title, 0x40 | 0x40000)  # info icon, topmost
            threading.Thread(target=_show, daemon=True).start()
    except Exception as e:
        logging.warning(f"⚠️ Could not show native notice ({e}): {message}")


def _launch_chrome_with_extension():
    """Replaces what the old launcher scripts did — opens Chrome on the
    user's REAL profile (whichever one is already logged into
    PocketOption, or 'Default' otherwise). Never crashes the engine if
    Chrome can't be found/launched; just logs it.

    IMPORTANT: Chrome removed the ability to auto-load an unpacked
    extension via the --load-extension command-line flag in official
    'Chrome' branded builds starting at Chrome 137 (Google did this
    deliberately, since that flag was commonly abused to smuggle in
    malware — see their own announcement). There is no supported
    command-line or background way around this anymore on a normal
    personal computer:
      - Chrome also refuses to honor an internal chrome:// URL (like
        chrome://extensions) passed as a command-line startup argument —
        confirmed directly (2026-12-27): it silently opens a blank New Tab
        instead, with or without this script involved at all.
      - Chrome also protects the 'Developer mode' preference (and the
        unpacked-extension registration itself) with a tamper-detection
        signature stored alongside it. Editing that value directly without
        also forging a matching signature gets silently reset back by
        Chrome on its very next launch. Forging that signature is a real,
        documented technique — but it's one security researchers describe
        as a malware/backdooring method, not a legitimate automation
        trick, so this deliberately does not attempt it.
    So this function no longer tries either of those. The only thing left
    that's genuinely automatable — and still genuinely useful — is: find
    the right Chrome profile, open Chrome straight to PocketOption on it
    every time, and show a clear one-time reminder (a native popup, not
    just a log line) of the 3 manual clicks needed the very first time on
    a new machine: chrome://extensions -> Developer mode -> Load unpacked.
    After that one time, it's permanent and this never asks again."""
    try:
        first_time = not _extension_already_loaded()

        if _is_chrome_running():
            if first_time:
                msg = (
                    "Chrome is already open. To finish the one-time extension setup, please "
                    "fully quit Chrome, then run ZigZag Sniper again."
                )
                logging.warning(f"⚠️ {msg}")
                _notify_user(msg)
            else:
                logging.info(
                    "ℹ️ Chrome is already open and the extension is already loaded from a "
                    "previous run — starting the engine without touching Chrome."
                )
            return

        base_dir = _extension_dir()
        profile_name = _find_pocketoption_profile_name()
        url = "https://pocketoption.com/en/cabinet/demo-quick-high-low/"

        # Chrome's own internal startup chatter (GPU/EGL driver warnings,
        # the GoogleUpdater helper checking in, font-registry messages,
        # etc.) would otherwise print straight into this engine's own
        # terminal/log, since a launched child process inherits its
        # parent's output streams by default. None of that is ours to show
        # — discard it.
        devnull = subprocess.DEVNULL
        # Detach Chrome into its own session (POSIX) / process group
        # (Windows) so it keeps running independently of this engine —
        # confirmed (2026-12-27) that without this, stopping the engine
        # (Ctrl+C) was also killing the Chrome window it had opened, since
        # it was still tied to the same terminal session.
        popen_kwargs = {"stdout": devnull, "stderr": devnull}
        if sys.platform.startswith("win"):
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        if sys.platform == "darwin":
            # Launch Chrome's actual program file directly rather than going
            # through the 'open' command — 'open -na ... --args ...' was
            # found (2026-12-27) to unreliably forward a trailing URL
            # argument on some setups. Launching the real binary directly is
            # the same reliable approach already used below on Windows.
            mac_chrome_binary = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
            if os.path.isfile(mac_chrome_binary):
                subprocess.Popen([
                    mac_chrome_binary,
                    f"--profile-directory={profile_name}",
                    url,
                ], **popen_kwargs)
            else:
                # Rare: Chrome installed somewhere nonstandard. Fall back to
                # the old wrapper rather than fail outright.
                subprocess.Popen([
                    "open", "-na", "Google Chrome", "--args",
                    f"--profile-directory={profile_name}",
                    url,
                ], **popen_kwargs)
        elif sys.platform.startswith("win"):
            chrome_path = (
                shutil.which("chrome.exe") or shutil.which("chrome")
                or r"C:\Program Files\Google\Chrome\Application\chrome.exe"
            )
            subprocess.Popen([
                chrome_path,
                f"--profile-directory={profile_name}",
                url,
            ], **popen_kwargs)
        else:
            logging.warning("⚠️ Chrome auto-launch skipped — unsupported platform.")
            return

        if first_time:
            logging.info(f"🌐 Chrome launched on profile '{profile_name}'.")
            _notify_user(
                "ZigZag Sniper is open. One-time setup needed on this computer: go to "
                "chrome://extensions, turn on 'Developer mode' (top right), click "
                "'Load unpacked', and select the 'Extension' folder sitting next to this "
                f"program ({base_dir}). After this one time, it stays loaded automatically "
                "and this message won't show again."
            )
            _mark_extension_loaded()
        else:
            logging.info(f"🌐 Chrome launched on profile '{profile_name}'.")
    except Exception as e:
        logging.warning(f"⚠️ Could not auto-launch Chrome ({e}) — open it manually if needed.")


async def main():
    app = web.Application()
    cors = aiohttp_cors.setup(app, defaults={"*": aiohttp_cors.ResourceOptions(allow_credentials=True, expose_headers="*", allow_headers="*")})
    cors.add(app.router.add_post('/control', handle_request))
    asyncio.create_task(strategy_loop())
    asyncio.create_task(connection_monitor())
    asyncio.create_task(payout_monitor())
    asyncio.create_task(friday_closure_monitor())
    asyncio.create_task(balance_refresher())
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    bind_host = _enforce_local_only_bind(LOCAL_ONLY_HOST)
    await web.TCPSite(runner, bind_host, ENGINE_PORT).start()

    # FIXED: Replaced raw print with structured logging to keep text logs perfectly aligned
    logging.info(f"🚀 Engine ONLINE on Port {ENGINE_PORT} (127.0.0.1 only — not reachable from other devices)")
    await asyncio.Event().wait()

if __name__ == "__main__":
    if _engine_already_running():
        # Another copy is already up and serving — just open Chrome for the
        # user (same as double-clicking used to via the old launcher
        # script) and exit, instead of starting a second server on top of
        # the one already running.
        logging.info("ℹ️ Engine already running — opening Chrome only, not starting a second copy.")
        _launch_chrome_with_extension()
        sys.exit(0)

    _launch_chrome_with_extension()
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        sys.exit(0)
