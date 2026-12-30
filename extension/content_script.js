const API_URL = "http://localhost:5005/control";

// --- SINGLE-TAB LOCK (added 2026-12-26) ---
// A fresh id per page load, used so the engine can tell this tab apart from
// any other PocketOption tab/profile that might also be polling it — see
// handle_request()'s lock check on the engine side. Every call to API_URL
// gets this attached automatically below, via a scoped fetch() wrapper —
// content scripts run in their own isolated JS world, so this never touches
// or affects PocketOption's own page code, only this extension's requests.
const TAB_ID = (window.crypto && crypto.randomUUID)
    ? crypto.randomUUID()
    : ('tab_' + Math.random().toString(36).slice(2) + Date.now());
let zzLockedOut = false;   // true once the engine tells us another tab owns it

const _zzNativeFetch = window.fetch.bind(window);
window.fetch = function(input, init) {
    try {
        if (input === API_URL && init && typeof init.body === 'string') {
            const parsed = JSON.parse(init.body);
            parsed.tab_id = TAB_ID;
            init = Object.assign({}, init, { body: JSON.stringify(parsed) });
        }
    } catch (e) { /* malformed body or something unexpected — just send as-is */ }
    return _zzNativeFetch(input, init);
};

// ==============================================================================
// AUTOMATIC SSID CAPTURE
// ------------------------------------------------------------------------------
// ssid_hook.js (page world, document_start) copies the page's own login message
// 42["auth",{...}] and posts it here. The SSID never leaves this computer: it is
// only ever sent to the local engine at API_URL, exactly like the pasted one was.
// If the manifest did not load ssid_hook.js early, we inject the same hook inline
// as a fallback (it then catches the NEXT login, so one page reload may be needed).
// ==============================================================================
let capturedSsid = "";
let ssidManualEdit = false;        // true once the user types/pastes into the box themselves
let lastAutoFilled = "";
const SSID_HOOK_FALLBACK = function () {
    if (window.__zzSsidHook) return;
    window.__zzSsidHook = true;
    try {
        const proto = window.WebSocket && window.WebSocket.prototype;
        if (!proto) return;
        const originalSend = proto.send;
        proto.send = function (data) {
            try {
                if (typeof data === "string" && data.indexOf('42["auth"') === 0 && data.indexOf('"session"') > 0) {
                    try { document.documentElement.setAttribute("data-zz-ssid", data); } catch (e) {}
                    window.postMessage({ zzSsid: true, ssid: data }, "*");
                }
            } catch (e) {}
            return originalSend.apply(this, arguments);
        };
    } catch (e) {}
};
const ssidIsDemo = (s) => {
    const m = /"isDemo"\s*:\s*(true|false|1|0)/i.exec(String(s));
    return m ? ["1", "true"].includes(m[1].toLowerCase()) : null;
};
const refreshSsidUI = () => {
    const box = document.getElementById('token');
    const status = document.getElementById('ssid_status');
    if (!box || !status) return;
    if (capturedSsid && !ssidManualEdit) {
        box.value = capturedSsid;
        lastAutoFilled = capturedSsid;
    }
    if (capturedSsid && !ssidManualEdit) {
        const demo = ssidIsDemo(capturedSsid);
        status.textContent = demo === null ? "🔑 SSID captured automatically"
            : demo ? "🔑 Auto-captured: DEMO account" : "🔑 Auto-captured: REAL account";
        status.style.color = demo === false ? "#4da6ff" : "#00ff88";
    } else if (ssidManualEdit) {
        status.textContent = "🔑 Using the SSID you pasted";
        status.style.color = "#ffcc00";
    }
};
window.addEventListener("message", (e) => {
    if (e.source !== window || !e.data || e.data.zzSsid !== true) return;
    const s = String(e.data.ssid || "");
    if (!/^42\["auth"/.test(s) || !/"session"\s*:\s*"/.test(s)) return;
    capturedSsid = s;
    refreshSsidUI();
});
// The page usually logs in BEFORE this script loads, so pick up what the hook already saved.
try {
    const early = document.documentElement.getAttribute("data-zz-ssid");
    if (early && /^42\["auth"/.test(early) && /"session"\s*:\s*"/.test(early)) capturedSsid = early;
} catch (e) {}
try {
    const el = document.createElement('script');
    el.textContent = `(${SSID_HOOK_FALLBACK.toString()})();`;
    (document.documentElement || document.head || document).appendChild(el);
    el.remove();
} catch (e) { /* page may block inline scripts; ssid_hook.js from the manifest still works */ }

const initZigZagBot = () => {
    if (document.getElementById('zigzagbot_container')) return;

    // --- PERSISTENCE LOGIC ---
    const loadSavedData = () => {
        const saved = JSON.parse(localStorage.getItem('zigzag_risk_v2') || "{}");
        if (saved.token) document.getElementById('token').value = saved.token;
        if (saved.asset) document.getElementById('manual_asset').value = saved.asset;
        if (saved.risk) document.getElementById('funds_to_risk').value = saved.risk;
        if (saved.goal) document.getElementById('daily_goal').value = saved.goal;
        if (saved.min) document.getElementById('min_payout').value = saved.min;
        if (saved.base) document.getElementById('base').value = saved.base;
        if (saved.expiry) document.getElementById('expiry').value = saved.expiry;
        if (saved.tf) document.getElementById('tf').value = saved.tf;
        if (saved.as !== undefined) document.getElementById('autoswitch_toggle').checked = !!saved.as;
        if (saved.mults) {
            saved.mults.split(',').forEach((v, i) => {
                const input = document.getElementById(`m_${i}`);
                if (input) input.value = v;
            });
        }
    };
    const saveCurrentData = (p) => {
        const mults = Array.from(document.querySelectorAll('.mult-input')).map(i => i.value).join(',');
        localStorage.setItem('zigzag_risk_v2', JSON.stringify({
            token: ssidManualEdit ? p.ssid : "", asset: p.asset, risk: p.funds_to_risk, goal: p.daily_goal,
            min: p.min_payout, base: p.base_amount, expiry: p.duration, tf: p.chart_tf, mults: mults,
            as: document.getElementById('autoswitch_toggle')?.checked !== false
        }));
    };

    // How many of the 20 multiplier boxes are currently unlocked/visible.
    // Starts at 10 (same as the old fixed 10-box grid) and grows by 2 per
    // "+" click, up to 20. Smart Stake can also push this up on its own
    // (see applyUnlockedBoxCount's caller in the STATUS poll below) if
    // LEVELS is set higher than whatever's currently unlocked. Declared
    // here, ahead of loadSavedData()/applyUnlockedBoxCount() below, since
    // both read it on this very first call.
    let unlockedBoxCount = 10;

    const botUI = document.createElement('div');
    botUI.id = 'zigzagbot_container';
    botUI.style.cssText = `position: fixed; top: 20px; left: 20px; width: 340px; background: #0a0a0a; color: white; font-family: sans-serif; padding: 12px; border: 1px solid #333; z-index: 2147483647; border-radius: 8px; box-shadow: 0px 10px 30px rgba(0,0,0,0.5); font-size: 11px; user-select: none;`;
    
    botUI.innerHTML = `
      <div id="drag_handle" style="cursor: move; background: #1a1a1a; margin: -12px -12px 12px -12px; padding: 5px; text-align: center; font-size: 9px; color: #00ff88; border-radius: 8px 8px 0 0; letter-spacing: 1px; opacity: 0.8; font-weight: bold;">::: ZIGZAG SNIPER :::</div>
     
      <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 8px;">
        <div>
            <h3 style="margin:0; color:#00ff88; font-size: 18px; line-height: 1;">ZIGZAG <span style="color:#fff; font-weight:100;">SNIPER</span></h3>
            <div id="ui_watching" style="font-size: 10px; color: #00ff88; font-family: monospace; font-weight: bold; margin-top:2px;">SELECT ASSET</div>
        </div>
        <div style="text-align: right;">
            <div id="ui_virtual_balance" style="color:#fff; font-weight:bold; font-size: 22px; line-height: 0.9;">$0.00</div>
            <div id="ui_mode" style="font-size: 8px; color: #ff4d4d; letter-spacing:1px; margin-top: 4px; font-weight: bold;">OFFLINE</div>
        </div>
      </div>

      <!-- Rolling activity ticker — mirrors the engine's activity_log, marquee-
           style (right to left). Hidden whenever there's nothing to show
           (bot not active/connected, or no entries yet). -->
      <div id="activity_ticker_wrap" style="display:none; overflow:hidden; white-space:nowrap; background:#111; border:1px solid #222; border-radius:4px; padding:4px 0; margin-bottom:10px;">
        <div id="activity_ticker_track" style="display:inline-block; white-space:nowrap; font-size:9px; color:#00d9ff; font-weight:bold; font-family:monospace;"></div>
      </div>

      <!-- Order-refusal banner — visible from the 1st refusal, not just the
           3rd (which separately pops up a hard-stop alert). Cleared on the
           next successful order or a fresh SYNC. -->
      <div id="refusal_banner" style="display:none; font-size:9px; color:#ff4d4d; background:rgba(255,77,77,0.1); border:1px solid #442222; border-radius:4px; padding:4px 6px; margin-bottom:10px; font-weight:bold; text-align:center;"></div>

      <div style="background: #111; padding: 10px; border-radius: 6px; border: 1px solid #333; margin-bottom: 12px;">
        <input type="text" id="token" placeholder="SSID (filled in automatically)" style="width:94%; background:#000; color:#00ff88; border:1px solid #444; padding:6px; font-size: 10px; margin-bottom: 4px; border-radius: 4px; outline:none;">
        <div id="ssid_status" style="font-size:9px; color:#888; margin-bottom:8px; font-weight:bold;">🔑 waiting for the PocketOption login...</div>
        
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px;">
            <div><label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">ASSET <span id="switch_asset_btn" title="Switch asset" style="cursor:not-allowed; color:#444; font-weight:bold; font-size:11px; user-select:none; transition: color 0.2s ease;">⇄</span></label><input id="manual_asset" value="EURUSD_otc" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size: 10px; border-radius: 4px; outline:none;"></div>
            <div><label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">RISK $</label><input type="number" id="funds_to_risk" value="400" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size: 10px; border-radius: 4px; outline:none;"></div>
            <div><label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">GOAL $</label><input type="number" id="daily_goal" value="50" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size: 10px; border-radius: 4px; outline:none;"></div>
            
            <div><label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">STAKE <span id="stake_current_dot" class="zz-blink-c" style="display:none; width:6px; height:6px; border-radius:50%; background:#3399ff; margin-left:2px;"></span></label><input type="number" id="base" value="10" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size: 10px; border-radius: 4px; outline:none;"></div>
            <div><label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">EXP (S)</label><input type="number" id="expiry" value="5" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size: 10px; border-radius: 4px; outline:none;"></div>
            <div><label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">CHART</label><input type="number" id="tf" value="5" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size: 10px; border-radius: 4px; outline:none;"></div>
        </div>
        
        <!-- NEEDFUL FIX 1: Visual layout updated to include a clean Live Payout indicator text label -->
        <div style="margin-top:10px; display: flex; align-items: center; justify-content: space-between;">
            <div style="display: flex; align-items: center;">
                <label style="font-size:9px; color:#ffcc00; margin-right:8px; font-weight:bold;">MIN PAYOUT %</label>
                <input type="number" id="min_payout" value="90" style="width:50px; background:#000; color:#00ff88; border:1px solid #444; padding:4px; font-size: 11px; border-radius: 4px; text-align:center; outline:none; transition: all 0.3s ease; font-weight:bold;">
            </div>
            <div style="text-align: right; margin-right: 8px;">
                <span style="font-size: 9px; color: #888; font-weight: bold; display: block; line-height: 1;">LIVE RATE</span>
                <span id="ui_live_payout" style="font-size: 13px; color: #00ff88; font-family: monospace; font-weight: bold; display: block; margin-top: 2px;">0%</span>
            </div>
        </div>
        <div style="margin-top:8px; display: flex; align-items: center; justify-content: space-between;">
            <div style="display:flex; align-items:center;" title="When ON, the bot works out the stake for every recovery step itself from Levels, Base Stake, Funds to Risk and Minimum Payout — the multiplier boxes become a read-only result instead of an input. Off by default.">
                <label style="font-size:9px; color:#ffcc00; margin-right:6px; font-weight:bold; cursor:pointer;" for="smart_stake_toggle">SMART STAKE</label>
                <input type="checkbox" id="smart_stake_toggle" style="width:14px; height:14px; cursor:pointer; accent-color:#00ff88;">
            </div>
            <div style="display:flex; align-items:center;" title="When ON, the bot will hunt for a different asset with an acceptable payout if this one stays below your minimum too long. When OFF, it only pauses and waits on this asset.">
                <label style="font-size:9px; color:#ffcc00; margin-right:6px; font-weight:bold; cursor:pointer;" for="autoswitch_toggle">AUTO-SWITCH (AS)</label>
                <input type="checkbox" id="autoswitch_toggle" checked style="width:14px; height:14px; cursor:pointer; accent-color:#00ff88;">
            </div>
        </div>
      </div>

      <!-- SMART STAKE QUESTIONNAIRE — replaces the multiplier boxes right after
           SYNC, only when the toggle above is on. Hidden otherwise. -->
      <div id="smart_stake_panel" style="display:none; background:#111; padding:10px; border-radius:6px; border:1px solid #333; margin-bottom: 12px;">
        <div style="font-size:10px; color:#00ff88; font-weight:bold; margin-bottom:8px; text-align:center;">SMART STAKE SETUP</div>
        <div style="display:grid; grid-template-columns: 1fr 1fr; gap:8px; margin-bottom:8px;">
            <div>
                <label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">LEVELS (2-21)</label>
                <input type="number" id="ss_levels" value="8" min="2" max="21" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size:10px; border-radius:4px; outline:none;">
            </div>
            <div>
                <label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">BASE STAKE $</label>
                <input type="number" id="ss_base_mirror" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size:10px; border-radius:4px; outline:none;">
            </div>
            <div>
                <label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">FUNDS TO RISK $</label>
                <input type="number" id="ss_funds_mirror" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size:10px; border-radius:4px; outline:none;">
            </div>
            <div>
                <label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">MIN PAYOUT %</label>
                <input type="number" id="ss_min_payout_mirror" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size:10px; border-radius:4px; outline:none;">
            </div>
        </div>
        <div style="display:flex; gap:10px; justify-content:center; margin-bottom:8px; font-size:10px; color:#ccc; font-weight:bold;">
            <label style="cursor:pointer;"><input type="radio" name="ss_ladder_mode" value="FIXED" checked> Fixed Ladder</label>
            <label style="cursor:pointer;"><input type="radio" name="ss_ladder_mode" value="LIVE"> Live Ladder</label>
        </div>
        <div id="ss_profit_mode_wrap" style="display:none; gap:10px; justify-content:center; margin-bottom:8px; font-size:10px; color:#ccc; font-weight:bold;">
            <label style="cursor:pointer;"><input type="radio" name="ss_profit_mode" value="A" checked> Strictly Funds to Risk</label>
            <label style="cursor:pointer;"><input type="radio" name="ss_profit_mode" value="B"> Use Profit As It Builds</label>
        </div>
        <div id="ss_error" style="font-size:9px; color:#ff4d4d; text-align:center; margin-bottom:6px; min-height:12px; font-weight:bold;"></div>
        <button id="ss_affirm" style="width:100%; padding:10px; background:#00ff88; color:black; border:none; font-weight:bold; cursor:pointer; border-radius:5px; font-size:11px;">AFFIRM</button>
      </div>

      <!-- WHEEL (added 2026-12-29): fixed-height scrollable viewport so the
           panel's footprint never grows no matter how many of the 20 boxes
           are unlocked — same idea as a picker wheel, scroll up/down to see
           the rest instead of the extension getting taller. Always holds
           all 20 boxes in the DOM (so IDs/overlays/listeners never need to
           be rebuilt); boxes past unlockedBoxCount are just display:none
           until the + button reveals them. Height is 5 rows (10 boxes) —
           the same amount that used to be shown statically before this. -->
      <div id="multiplier_scroll" style="max-height: 168px; overflow-y: auto; margin-bottom: 8px; scroll-behavior: smooth;">
          <div id="multiplier_grid" style="display: grid; grid-template-columns: 1fr 1fr; gap: 6px;">
              ${Array.from({length: 20}).map((_, i) => `
                  <div class="m-box" id="box_container_${i}" style="display:flex; align-items:center; background:#111; padding:4px; border-radius:4px; border:1px solid #222; transition: all 0.3s ease; position:relative;">
                      <span style="font-size:8px; color:#666; width:15px;">${i + 1}</span>
                      <input type="number" step="0.1" id="m_${i}" name="zz_mult_box_${i}" class="mult-input" placeholder="1.0" autocomplete="off" data-lpignore="true" data-form-type="other" style="width:100%; background:transparent; color:#fff; border:none; padding:4px; font-size:12px; text-align:center; font-weight:bold; outline:none; -moz-appearance:textfield;">
                      <span id="m_ssdisplay_${i}" style="display:none; position:absolute; left:19px; right:3px; top:2px; bottom:2px; background:transparent; color:#fff; font-size:12px; font-weight:bold; text-align:center; line-height:22px; border-radius:3px; pointer-events:none;"></span>
                      <span id="m_current_${i}" class="zz-blink-c" style="display:none; position:absolute; right:3px; top:1px; font-size:13px; line-height:1; color:#3399ff; font-weight:bold; text-shadow:0 0 4px rgba(51,153,255,0.8);">C</span>
                      <span id="m_end_${i}" style="display:none; position:absolute; right:3px; bottom:1px; font-size:9px; line-height:1; color:#ff4d4d; font-weight:bold; text-shadow:0 0 4px rgba(255,77,77,0.7);">END</span>
                  </div>
              `).join('')}
          </div>
      </div>
      <div id="add_boxes_wrap" style="text-align:center; margin-bottom: 12px;">
          <button id="add_boxes_btn" title="Show 2 more levels (up to 20)" style="width:100%; padding:5px; background:#111; color:#00ff88; border:1px dashed #333; font-weight:bold; cursor:pointer; border-radius:5px; font-size:13px;">+</button>
      </div>

      <div style="display: flex; gap: 6px;">
        <button id="sync" style="flex: 2; padding: 12px; background:#00ff88; color:black; border:none; font-weight:bold; cursor:pointer; border-radius:5px; font-size: 12px;">SYNC & START</button>
        <button id="pause_btn" style="flex: 1; padding: 10px; background:#ffcc00; color:black; border:none; font-weight:bold; cursor:pointer; border-radius:5px; font-size: 10px; display:none;">PAUSE</button>
        <button id="stop" style="flex: 1; padding: 10px; background:#333; color:white; border:none; font-weight:bold; cursor:pointer; border-radius:5px; font-size: 10px;">STOP</button>
      </div>
      <div id="extend_trial_wrap" style="text-align:center; margin-top:4px; display:none;">
        <span id="extend_trial" style="font-size:9px; color:#ff4d4d; cursor:pointer; user-select:none; text-decoration:underline; font-weight:bold;">🔑 TRIAL EXPIRED — Extend</span>
      </div>
    `;

    document.body.appendChild(botUI);

    // --- SINGLE-TAB LOCK overlay --- covers the panel in place whenever the
    // engine says another tab/profile already owns it (see TAB_ID / the
    // fetch wrapper above, and the STATUS-poll handling below). Polling
    // keeps running underneath so it disappears on its own the moment the
    // other tab closes and this one gets the lock.
    const lockOverlay = document.createElement('div');
    lockOverlay.id = 'zigzag_lock_overlay';
    lockOverlay.style.cssText = `display:none; position: fixed; top: 20px; left: 20px; width: 340px; min-height: 80px; background: rgba(10,10,10,0.97); color: #ff4d4d; font-family: sans-serif; padding: 16px; border: 1px solid #ff4d4d; z-index: 2147483647; border-radius: 8px; box-shadow: 0px 10px 30px rgba(0,0,0,0.6); font-size: 12px; font-weight: bold; text-align: center; line-height: 1.4;`;
    lockOverlay.innerText = "ZigZag Sniper is already active on another tab/profile.";
    document.body.appendChild(lockOverlay);

    // Ticker marquee keyframes — injected once. Starts fully off-screen to
    // the right and scrolls left to fully off-screen on the left, same as a
    // classic ad-board/news ticker.
    const tickerStyle = document.createElement('style');
    tickerStyle.textContent = `
        @keyframes zz_ticker_scroll {
            from { transform: translateX(100%); }
            to   { transform: translateX(-100%); }
        }
        @keyframes zz_blink {
            0%, 100% { opacity: 1; }
            50% { opacity: 0.15; }
        }
        .zz-blink-c {
            animation: zz_blink 0.9s step-start infinite;
        }
        /* Added 2026-12-29 — hides the native up/down spinner on the
           multiplier number inputs. Chrome renders these right where the
           read-only ratio overlay's text sits, so on a box the browser also
           decides to autofill (easy to trigger on a brand-new input id it's
           never seen before — exactly what boxes 11-20 are, being new this
           session), the spinner plus the autofill highlight plus our own
           overlay number could all visually stack in the same small box,
           looking like colliding/doubled digits. */
        .mult-input::-webkit-outer-spin-button,
        .mult-input::-webkit-inner-spin-button {
            -webkit-appearance: none;
            margin: 0;
        }
    `;
    document.head.appendChild(tickerStyle);

    loadSavedData();
    applyUnlockedBoxCount();
    document.getElementById('add_boxes_btn').onclick = (ev) => {
        unlockedBoxCount = Math.min(20, unlockedBoxCount + 2);
        applyUnlockedBoxCount();
        // Click feedback (added 2026-12-29) — a quick green flash + press-down
        // so clicking it actually feels like it registered, instead of nothing
        // visibly happening until you notice new boxes appeared below.
        const btn = ev.currentTarget;
        if (btn) {
            btn.style.transition = 'none';
            btn.style.background = '#00ff88';
            btn.style.color = '#000';
            btn.style.transform = 'scale(0.96)';
            setTimeout(() => {
                btn.style.transition = 'background 0.3s ease, color 0.3s ease, transform 0.15s ease';
                btn.style.background = '#111';
                btn.style.color = '#00ff88';
                btn.style.transform = 'scale(1)';
            }, 120);
        }
    };

    // Typing or pasting in the box means "use mine". An empty box goes back to automatic.
    document.getElementById('token').addEventListener('input', (ev) => {
        const v = ev.target.value.trim();
        ssidManualEdit = v !== "" && v !== lastAutoFilled;
        if (!v) { ssidManualEdit = false; refreshSsidUI(); }
        else if (ssidManualEdit) refreshSsidUI();
    });
    refreshSsidUI();
    setTimeout(() => {
        const st = document.getElementById('ssid_status');
        if (st && !capturedSsid && !ssidManualEdit) {
            st.textContent = "🔑 not captured yet: press F5 once (or paste the SSID)";
            st.style.color = "#ffcc00";
        }
    }, 8000);

    // --- PAGE PAYOUT SCRAPER ---
    // Converts bot symbol format to PocketOption display format
    // e.g. AUDCAD_otc → AUD/CAD OTC, EURUSD_otc → EUR/USD OTC
    const symbolToDisplayName = (symbol) => {
        if (!symbol) return '';
        let s = symbol.toUpperCase();
        const isOtc = s.endsWith('_OTC');
        if (isOtc) s = s.replace('_OTC', '');

        // Crypto with hyphen e.g. BNB-USD — keep as is
        if (s.includes('-')) return isOtc ? s + ' OTC' : s;

        // Stocks starting with # e.g. #AAPL — keep as is
        if (s.startsWith('#')) return isOtc ? s + ' OTC' : s;

        // Standard 6-char pairs e.g. AUDCAD → AUD/CAD, AEDCNY → AED/CNY
        if (s.length === 6 && /^[A-Z]+$/.test(s)) {
            s = s.slice(0, 3) + '/' + s.slice(3);
            return isOtc ? s + ' OTC' : s;
        }

        // Longer pairs e.g. EURHUF, GBPAUD (6+ chars all letters)
        if (s.length >= 6 && /^[A-Z0-9]+$/.test(s)) {
            s = s.slice(0, 3) + '/' + s.slice(3);
            return isOtc ? s + ' OTC' : s;
        }

        // Fallback — return as is
        return isOtc ? s + ' OTC' : s;
    };

    // Reads the live payout from the specific payout element in the trade
    // panel — targets .estimated-profit-block__percent directly rather
    // than scanning the whole panel for anything shaped like a
    // percentage, which was picking up unrelated numbers elsewhere in
    // that region (bonus banners, other stats, etc). The number itself
    // sits as a text node in the parent element, with this span holding
    // only the "%" symbol, so we read the parent's full text.
    const scrapeTradePanelPayout = () => {
        try {
            const percentEl = document.querySelector('.estimated-profit-block__percent');
            if (percentEl && percentEl.parentElement) {
                const text = percentEl.parentElement.innerText || percentEl.parentElement.textContent || '';
                const match = text.match(/(\d+)/);
                if (match) {
                    const val = parseInt(match[1]);
                    if (!isNaN(val) && val >= 10 && val <= 100) return val;
                }
            }
        } catch(e) {}
        return 0; // Return 0 if not found — engine falls back to WebSocket payout
    };

    // Reads whichever pair is actually loaded on the chart right now, via
    // PocketOption's own <span class="current-symbol"> label. This is
    // separate from the sidebar list — a sidebar row can exist for an asset
    // without that asset being the one currently open/live on the chart.
    // Note: this label omits " OTC" (shows "AUD/CAD", not "AUD/CAD OTC"),
    // so comparisons strip the OTC suffix on both sides to line them up.
    const getCurrentlyOpenAsset = () => {
        try {
            const el = document.querySelector('.current-symbol');
            if (el) return el.innerText.trim().toUpperCase().replace(' OTC', '');
        } catch (e) {}
        return '';
    };

    // --- GLOBAL STATE TRACKING ---
    let payoutAlerted = false;
    let shownEngineAlerts = new Set(); // Tracks which engine alerts have already been shown
    let goalReachedAlerted = false;
    let outOfFundsAlerted = false;
    let disconnectedAlerted = false;
    let engineSyncedAlerted = false;
    let payoutStableSeconds = 0;
    let lastComputedPayout = 0; // This cycle's final scraped-vs-websocket decision, sent to the engine on the NEXT poll

    // --- MULTIPLIER WHEEL (added 2026-12-29) ---
    // applyUnlockedBoxCount() itself lives here as a function declaration,
    // which is hoisted and safe to call from anywhere in this scope — but
    // unlockedBoxCount is declared separately, right where botUI is built
    // (before loadSavedData()/applyUnlockedBoxCount() are first called),
    // because a `let` is NOT safe to read before ITS OWN line has run
    // (temporal dead zone). It used to sit here instead, after its first
    // caller — that threw "Cannot access 'unlockedBoxCount' before
    // initialization" on every page load, which killed the whole init
    // function partway through, before the drag-handle listener or the
    // status-polling loop were ever reached. Fixed 2026-12-29.
    function applyUnlockedBoxCount() {
        for (let i = 0; i < 20; i++) {
            const box = document.getElementById(`box_container_${i}`);
            if (box) box.style.display = (i < unlockedBoxCount) ? 'flex' : 'none';
        }
        const btn = document.getElementById('add_boxes_btn');
        const wrap = document.getElementById('add_boxes_wrap');
        if (wrap) wrap.style.display = (unlockedBoxCount >= 20) ? 'none' : 'block';
        if (btn) btn.disabled = unlockedBoxCount >= 20;
    }
    // Last current_step seen — used only to detect the moment a cycle resets
    // back to 0 (win, or a fresh SYNC), so the wheel can scroll back to the
    // top automatically instead of staying wherever a long recovery run left it.
    let lastSeenStep = 0;

    // Rolling activity-log mirror — the content-script half of the pipeline
    // for a future "ad board"-style moving ticker. The engine only sends
    // entries while it's actively running and connected (see STATUS handler);
    // this just keeps the latest batch around so a display can be built on
    // top of it later without changing how the data gets here. Not rendered
    // anywhere yet — display design is deferred.
    let activityLog = [];

    // Applies a new ticker string as a CONTINUOUSLY looping scroll — the
    // text is doubled (text + separator + text) and the loop travels
    // exactly ONE copy's width, so the moment the first copy's tail exits
    // on the left, the second copy is sitting right where the first one
    // started: no blank gap, no "wait for it to come back around" — it's
    // always full of visible, moving text. (A straight off-screen-right to
    // off-screen-left pass looks fine in theory, but when the joined text
    // is much wider than the box, most of the cycle is spent with nothing
    // visible at all, which is exactly the "goes blank, only comes back at
    // the end" behavior being reported.) Records when this pass started
    // and how long it runs, so the poller below can tell whether a pass
    // has actually finished before deciding to cut it off with a new one.
    function applyTickerText(tickerWrap, tickerTrack, text) {
        tickerTrack.dataset.lastText = text;
        const SEP = '   •   ';
        tickerTrack.style.animation = 'none';
        tickerTrack.style.transform = 'none';
        if (tickerTrack._zzAnim) tickerTrack._zzAnim.cancel();

        // Measure one copy's width first, then double the content.
        tickerTrack.textContent = text;
        const singleWidth = tickerTrack.scrollWidth || 1;
        tickerTrack.textContent = text + SEP + text;

        const duration = Math.max(12, text.length * 0.18);
        tickerTrack._zzAnim = tickerTrack.animate(
            [
                { transform: 'translateX(0px)' },
                { transform: `translateX(${-singleWidth}px)` }
            ],
            { duration: duration * 1000, iterations: Infinity, easing: 'linear' }
        );
        tickerTrack.dataset.restartedAt = String(Date.now());
        tickerTrack.dataset.durationMs = String(duration * 1000);
    }

    // Pinned once, at the moment SYNC is clicked, from whatever asset was
    // typed in at that moment — true if it was an OTC pair, false if not.
    // Auto-switching only ever proposes assets in this SAME category for
    // the rest of the session, even after several switches, so an OTC
    // session never drifts into non-OTC pairs or vice versa.
    let syncedCategoryIsOtc = null;
    let lastAutoSwitchAttempt = 0; // throttle — no point hammering this every poll tick
    let payoutLowSince = 0; // 0 = currently fine; timestamp = been below minimum continuously since then
    const AUTO_SWITCH_WAIT_MS = 3 * 60 * 1000; // give the original asset 3 minutes to recover before trying elsewhere

    // --- ASSET-LIST "JUST OPENED" SETTLE GUARD ---
    // Confirmed by live testing: PocketOption's own sidebar briefly shows a
    // stale/wrong payout number for an instant right when the list first
    // opens (by a human click OR our own selectAssetOnPage click), before
    // settling to the real number a moment later. Reading it during that
    // window once caused the bot to wrongly unpause on a fake 92%. This
    // tracks when the list transitioned from closed->open and makes the
    // sidebar payout scrape unusable until LIST_SETTLE_MS has passed,
    // regardless of who opened it.
    let listWasOpenLastTick = false;
    let listOpenSince = 0;
    const LIST_SETTLE_MS = 1200;

    // --- ALERT RESETTER ---
    document.addEventListener('click', (e) => {
        if (e.target && e.target.id === 'sync') {
            outOfFundsAlerted = false;
            payoutAlerted = false;
            goalReachedAlerted = false;
            engineSyncedAlerted = false;
            payoutStableSeconds = 0;
            shownEngineAlerts.clear();
            const startAsset = document.getElementById('manual_asset')?.value || '';
            syncedCategoryIsOtc = startAsset.toUpperCase().includes('OTC');
            console.log(`♻️ Sniper Alerts Reset for new session. Category pinned: ${syncedCategoryIsOtc ? 'OTC' : 'non-OTC'}`);
        }
    });

    // Reads PocketOption's own asset-list panel (the sidebar showing every
    // pair with its live payout — confirmed structure: li.alist__item >
    // a.alist__link > span.alist__label (name) + span.alist__payout (%)).
    // Returns every visible row as {label, payout, isOtc}; rows that don't
    // parse cleanly are skipped rather than guessed at.
    const scrapeAssetList = () => {
        const out = [];
        try {
            document.querySelectorAll('.alist__item').forEach(li => {
                const labelEl = li.querySelector('.alist__label');
                const payoutEl = li.querySelector('.alist__payout');
                if (!labelEl || !payoutEl) return;
                const label = (labelEl.textContent || '').trim();
                const payoutMatch = (payoutEl.textContent || '').match(/(\d+)/);
                if (!label || !payoutMatch) return;
                const payout = parseInt(payoutMatch[1]);
                if (isNaN(payout)) return;
                out.push({ label, payout, isOtc: label.toUpperCase().includes('OTC') });
            });
        } catch (e) {}
        return out;
    };

    // Looks up one specific asset's payout straight from the sidebar list,
    // by matching its display name (e.g. "AUD/CAD") AND its OTC/non-OTC
    // category. Only works while the sidebar panel is actually open in the
    // DOM — confirmed via live testing that these row nodes aren't rendered
    // while the panel is closed, so this returns nothing until
    // selectAssetOnPage() (below) has opened it.
    // The isOtc check matters: a real pair and its OTC twin (e.g. "EUR/USD"
    // and "EUR/USD OTC") both collapse to the same base name once " OTC" is
    // stripped, so matching on name alone could silently pick up the WRONG
    // one's payout (confirmed by live testing — EUR/USD was reading
    // EUR/USD OTC's number).
    const scrapeSidebarPayoutFor = (base, isOtc) => {
        if (!base) return 0;
        const match = scrapeAssetList().find(c => c.label.toUpperCase().replace(' OTC', '') === base && c.isOtc === !!isOtc);
        return match ? match.payout : 0;
    };

    // --- CLICK-TO-PICK ASSET SELECTOR ---
    // Actually opens PocketOption's own asset-list sidebar and clicks the
    // matching row — the same two clicks a human makes — instead of just
    // reading whatever happens to already be in the DOM. This is what
    // keeps the chart genuinely loaded on the traded asset afterward, so
    // the existing trade-panel payout scrape (which only counts when the
    // open chart matches the traded asset) stays accurate continuously,
    // with no repeated flicker-open-and-close needed.
    //   1. Opener: <a class="pair-number-wrap"> — the "SYMBOL ▼" box at
    //      the top-left of the chart. Clicking it mounts the sidebar's
    //      row DOM (li.alist__item) if it isn't already open.
    //   2. Row: li.alist__item > span.alist__label (matched by text) >
    //      a.alist__link is the actual clickable element that loads that
    //      asset's chart — the <li> itself is not clickable.
    // Accepts either a raw bot symbol ("NZDUSD_otc") or an already
    // page-formatted label ("NZD/USD OTC").
    // Closes the sidebar if it's open. Only call this on a list that's
    // actually open.
    // Confirmed by live testing: re-clicking the "SYMBOL ▼" opener does NOT
    // reliably close the list — in the real world the list closes via an
    // outside-click listener, not by toggling the opener itself (a human
    // closes it by "clicking anywhere on the page", not by clicking the
    // opener a second time). So this simulates that outside click directly
    // on <body> instead of re-clicking the opener.
    const closeAssetListIfOpen = () => {
        try {
            if (scrapeAssetList().length === 0) return; // already closed
            document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
            document.body.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true }));
            document.body.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
        } catch (e) {
            console.error('closeAssetListIfOpen failed:', e);
        }
    };

    const selectAssetOnPage = async (assetSymbolOrLabel) => {
        try {
            if (!assetSymbolOrLabel) return false;
            const targetLabel = assetSymbolOrLabel.includes('/')
                ? assetSymbolOrLabel.toUpperCase()
                : symbolToDisplayName(assetSymbolOrLabel).toUpperCase();
            const targetBase = targetLabel.replace(' OTC', '');

            // Already on the right chart — nothing to click, leave
            // whatever the list's current open/closed state is alone.
            if (getCurrentlyOpenAsset() === targetBase) return true;

            // Open the sidebar if its row DOM isn't present yet. Only
            // close it again afterward if WE were the one who opened it —
            // if it was already open (e.g. the user opened it, or a
            // caller like the auto-switch discovery below already did),
            // leave closing it to whoever opened it.
            let weOpenedIt = false;
            if (scrapeAssetList().length === 0) {
                const opener = document.querySelector('a.pair-number-wrap');
                if (!opener) {
                    console.warn('⚠️ selectAssetOnPage: asset-list opener (a.pair-number-wrap) not found on page.');
                    return false;
                }
                opener.click();
                weOpenedIt = true;
                await new Promise(r => setTimeout(r, 400)); // let React mount the rows
            }

            const row = Array.from(document.querySelectorAll('.alist__item')).find(li => {
                const labelEl = li.querySelector('.alist__label');
                return labelEl && labelEl.textContent.trim().toUpperCase() === targetLabel;
            });
            if (!row) {
                console.warn(`⚠️ selectAssetOnPage: "${targetLabel}" not found in the sidebar list.`);
                if (weOpenedIt) closeAssetListIfOpen();
                return false;
            }
            const link = row.querySelector('.alist__link');
            if (!link) {
                if (weOpenedIt) closeAssetListIfOpen();
                return false;
            }
            link.click();

            // Give the page a moment to actually swap the chart before
            // anything downstream reads .current-symbol or scrapes payout.
            await new Promise(r => setTimeout(r, 500));
            const success = getCurrentlyOpenAsset() === targetBase;
            if (weOpenedIt) closeAssetListIfOpen();
            return success;
        } catch (e) {
            console.error('selectAssetOnPage failed:', e);
            return false;
        }
    };

    // --- AUDIO ENGINE ---
    const playAlertSound = (type = 'default') => {
        try {
            const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
            const oscillator = audioCtx.createOscillator();
            const gainNode = audioCtx.createGain();
            oscillator.connect(gainNode);
            gainNode.connect(audioCtx.destination);
            if (type === 'danger') {
                oscillator.type = 'sawtooth';
                oscillator.frequency.setValueAtTime(440, audioCtx.currentTime); 
            } else {
                oscillator.type = 'sine';
                oscillator.frequency.setValueAtTime(880, audioCtx.currentTime);
            }
            gainNode.gain.setValueAtTime(0.1, audioCtx.currentTime);
            oscillator.start();
            oscillator.stop(audioCtx.currentTime + 0.3);
        } catch (e) { console.log("🔈 Audio blocked."); }
    };

    // --- RECONCILE START ---
    // PAGE RESULT LOOKUP. Used only when the engine has lost track of a trade
    // (blackout, sleep, crash) and sends a "reconcile" request in its STATUS
    // reply. Reads PocketOption's own Closed-trades list to find that trade's
    // real result. Engines that never send a request are unaffected.
    let lastReconcileId = null;
    const parseMoney = (t) => {
        const n = parseFloat(String(t || '').replace(/[^0-9.\-]/g, ''));
        return isNaN(n) ? null : n;
    };
    const minuteKey = (ms) => {
        const d = new Date(ms);
        return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    };
    // "EUR/USD OTC" and "EURUSD_otc" both become "EURUSDOTC"
    const normAsset = (str) => {
        const raw = String(str || '').toUpperCase();
        return raw.replace(/OTC/g, '').replace(/[^A-Z0-9]/g, '') + (raw.includes('OTC') ? 'OTC' : '');
    };
    function readClosedRows() {
        const out = [];
        document.querySelectorAll('.deals-list__item').forEach(el => {
            if (el.getClientRects().length === 0) return;   // not on screen (other tab showing)
            const rows = el.querySelectorAll('.item-row');
            if (rows.length < 2) return;
            const names = [...rows[0].querySelectorAll('a')].map(x => x.textContent.trim()).filter(Boolean);
            const asset = names[names.length - 1];
            const time = rows[0].lastElementChild ? rows[0].lastElementChild.textContent.trim() : '';
            const arrow = rows[1].querySelector('i.fa-arrow-up, i.fa-arrow-down');
            const cells = rows[1].children;
            if (!asset || !arrow || cells.length < 3) return;
            out.push({
                asset: normAsset(asset),
                dir: arrow.classList.contains('fa-arrow-up') ? 'call' : 'put',
                stake: parseMoney(cells[0].textContent),
                returned: parseMoney(cells[1].textContent),
                net: parseMoney(cells[2].textContent),
                time: time
            });
        });
        return out;   // newest first, as the page lists them
    }
    function clickClosedTab() {
        const cand = [...document.querySelectorAll('a,li,div,span,button')].filter(e =>
            e.children.length === 0 && e.textContent.trim() === 'Closed' && e.getClientRects().length > 0);
        if (cand[0]) { cand[0].click(); return true; }
        return false;
    }
    async function handleReconcileRequest(req) {
        if (!req || req.request_id === lastReconcileId) return;
        lastReconcileId = req.request_id;
        const result = { request_id: req.request_id, outcome: 'NOT_FOUND', returned: null, net: null,
                         matches: 0, known_before: req.known_before || 0 };
        try {
            // The page shows time to the minute only, and it may be the open or
            // the close time — so allow the minute(s) the trade spanned, no more.
            const startMs = (req.placed_at - 2) * 1000;
            const endMs = (req.placed_at + req.duration + 2) * 1000;
            const minutes = new Set();
            for (let t = startMs; t <= endMs; t += 60000) minutes.add(minuteKey(t));
            minutes.add(minuteKey(endMs));
            const want = normAsset(req.asset);
            const scan = () => readClosedRows().filter(r =>
                r.asset === want && r.dir === req.direction && r.stake !== null &&
                Math.abs(r.stake - req.stake) < 0.005 && minutes.has(r.time));
            let rows = scan();
            if (rows.length <= result.known_before && clickClosedTab()) {
                await new Promise(res => setTimeout(res, 800));
                rows = scan();
            }
            result.matches = rows.length;
            // Rows matching this trade's signature that the engine already knows
            // about (earlier, already-settled identical trades) are subtracted.
            // The in-flight trade is the newest trade, so it is the newest row —
            // but only if there is at least one MORE matching row than expected.
            if (rows.length > result.known_before) {
                const row = rows[0];
                result.returned = row.returned;
                result.net = row.net;
                if (row.returned === null) result.outcome = 'UNREADABLE';
                else if (row.returned > req.stake + 0.004) result.outcome = 'WIN';
                else if (Math.abs(row.returned - req.stake) < 0.005) result.outcome = 'DRAW';
                else if (row.returned < 0.005) result.outcome = 'LOSS';
                else result.outcome = 'UNREADABLE';
            }
        } catch (e) { console.log('Reconcile lookup failed:', e); }
        try {
            await fetch(API_URL, { method: "POST", body: JSON.stringify({ action: 'RECONCILE_RESULT', ...result }) });
        } catch (e) { console.log('Reconcile report failed:', e); }
    }
    // --- RECONCILE END ---

    // --- RUNTIME POLLING LOOP ---
    setInterval(async () => {
        try {
            const minIn = document.getElementById('min_payout');
            const minP = parseInt(minIn.value) || 90;

            // Scrape live payout from PocketOption page for active asset
            const currentAsset = document.getElementById('manual_asset')?.value || '';
            const scrapedPayout = scrapeTradePanelPayout();
            
            const r = await fetch(API_URL, {
                method: "POST",
                // min_payout rides along on every background poll (not just SYNC)
                // so changing it in the panel takes effect live, within a second,
                // without touching step/stake/goal the way a full re-sync would.
                body: JSON.stringify({ action: 'STATUS', scraped_payout: scrapedPayout, final_payout: lastComputedPayout, min_payout: minP })
            });
            const d = await r.json();

            // --- SINGLE-TAB LOCK --- another tab/profile already owns the
            // engine right now. Show the overlay, hide the real panel, and
            // skip all normal status rendering below — but keep polling, so
            // this flips back the moment the other tab is gone.
            const lockOverlayEl = document.getElementById('zigzag_lock_overlay');
            if (d.locked) {
                if (!zzLockedOut) {
                    zzLockedOut = true;
                    if (lockOverlayEl) {
                        lockOverlayEl.innerText = d.message || "ZigZag Sniper is already active on another tab/profile.";
                        lockOverlayEl.style.display = "block";
                    }
                    botUI.style.display = "none";
                }
                return;
            } else if (zzLockedOut) {
                zzLockedOut = false;
                if (lockOverlayEl) lockOverlayEl.style.display = "none";
                botUI.style.display = "block";
            }

            if (d.reconcile) handleReconcileRequest(d.reconcile);   // engine lost a trade's result — look it up on the page

            if (d.status === "ok") {
                disconnectedAlerted = false;
                const modeEl = document.getElementById('ui_mode');
                const watchEl = document.getElementById('ui_watching');
                const livePayEl = document.getElementById('ui_live_payout'); // New layout locator reference
                const riskVal = parseFloat(document.getElementById('funds_to_risk').value) || 0;
                const virtualBalance = riskVal + d.daily_profit;
                const nextStake = parseFloat(d.current_stake) || 0;

                // Payout selection rule (page first, websocket as fallback)
                // — but ONLY on demo. Confirmed by live testing on
                // 2026-12-12: the websocket number stays consistent with
                // the real page on a live account, so there's no mismatch
                // to correct for there — skip all DOM scraping on live
                // entirely and just trust the websocket number directly.
                // On demo, where the mismatch is real:
                // - The sidebar list gives a page-scraped payout for the
                //   TRADED asset specifically, by name — correct whether or
                //   not that asset's own chart happens to be open.
                // - The trade-panel scrape is still used too, but only
                //   counts when the open chart actually matches the traded
                //   asset (otherwise that number belongs to a different pair).
                // - Whichever page source(s) found something, take the
                //   bigger of those vs. websocket (websocket has been
                //   observed running lower on demo) — websocket is the
                //   fallback only when neither page source found anything.
                let wsPayload = Number(d.payout) || 0;
                // Needed below regardless of demo/live (the auto-switch
                // block further down references tradedBase too), so this
                // stays outside the branch even though live doesn't use it
                // for payout itself.
                const tradedBase = symbolToDisplayName(currentAsset).toUpperCase().replace(' OTC', '');
                const tradedIsOtc = currentAsset.toUpperCase().includes('OTC');
                const openBase = getCurrentlyOpenAsset();

                // Track the list's open/closed transition every tick, so a
                // freshly-opened list (by anyone) gets a brief grace period
                // before its payout is trusted — see LIST_SETTLE_MS above.
                const listCurrentlyOpen = scrapeAssetList().length > 0;
                if (listCurrentlyOpen && !listWasOpenLastTick) {
                    listOpenSince = Date.now();
                }
                listWasOpenLastTick = listCurrentlyOpen;
                const sidebarSettled = !listCurrentlyOpen || (Date.now() - listOpenSince) >= LIST_SETTLE_MS;

                let liveApiPayout;
                if (d.is_demo === false) {
                    // Live account — websocket alone is the trusted source.
                    liveApiPayout = wsPayload;
                } else {
                    const assetMatchesChart = openBase && (openBase === tradedBase);
                    const sidebarPayout = sidebarSettled ? scrapeSidebarPayoutFor(tradedBase, tradedIsOtc) : 0;
                    const chartScrapedPayout = (assetMatchesChart && scrapedPayout > 0) ? scrapedPayout : 0;
                    const pagePayout = Math.max(sidebarPayout, chartScrapedPayout);

                    liveApiPayout = pagePayout > 0 ? Math.max(pagePayout, wsPayload) : wsPayload;
                }
                lastComputedPayout = liveApiPayout; // Sent to the engine on the NEXT poll cycle
                let isBelowMinimum = (liveApiPayout > 0 && liveApiPayout < minP);

                if (livePayEl) {
                    livePayEl.innerText = `${liveApiPayout}%`;
                    livePayEl.style.color = isBelowMinimum ? "#ff4d4d" : "#00ff88";
                }

                // NOTE: The premature balance check that used to live here
                // (nextStake > virtualBalance → immediate STOP + browser alert)
                // has been removed. It was firing every second via the polling
                // loop, beating the engine's own post-confirmation check because
                // daily_profit is deducted the moment a trade fires and is_trading
                // resets almost immediately after place_new_order returns —
                // meaning this fired before background_order_watchdog had confirmed
                // any outcome. The correct check now lives exclusively in
                // background_order_watchdog (after confirmed loss), appends to
                // state["alerts"] with a 🚨 marker, and the ENGINE ALERTS block
                // below already shows those as browser popups correctly.

                if (d.daily_profit >= d.daily_goal && !goalReachedAlerted) {
                    playAlertSound();
                    goalReachedAlerted = true;
                    fetch(API_URL, { method: "POST", body: JSON.stringify({action: 'STOP'}) });
                    alert("🏆 CONGRATULATIONS! Daily goal reached.");
                }

                // --- EXTEND TRIAL LINK: only visible once the trial has actually
                // expired. Hidden again the moment a successful extension clears
                // trial_expired server-side, and reappears automatically once
                // that 24h block also runs out — no page reload needed either
                // way, since this just follows the STATUS poll like everything
                // else on the panel.
                const extendWrap = document.getElementById('extend_trial_wrap');
                if (extendWrap) extendWrap.style.display = d.trial_expired ? 'block' : 'none';

                // --- ACTIVITY LOG MIRROR + TICKER DISPLAY ---
                if (d.activity_log && Array.isArray(d.activity_log)) {
                    activityLog = d.activity_log;
                }
                const tickerWrap = document.getElementById('activity_ticker_wrap');
                const tickerTrack = document.getElementById('activity_ticker_track');
                if (tickerWrap && tickerTrack) {
                    if (activityLog.length > 0) {
                        // The engine already orders this list by priority:
                        // anything urgent (paused, disconnected, Smart Stake
                        // change) comes first, then the journal newest-first.
                        // Take the top 15 in that order — NOT the array tail
                        // — so an urgent entry is never pushed out just
                        // because other journal items piled up after it, and
                        // it's the very first thing to scroll into view.
                        const STATUS_CATS = ['pause_state', 'connection', 'smart_stake'];
                        const text = activityLog.slice(0, 15).map(e => e.msg).join('   •   ');

                        // Whether something URGENT changed — i.e. the lead
                        // status entries themselves (pause/connection/smart
                        // stake), not just a new trade/journal item tacked
                        // on. Only an urgent change is allowed to cut off a
                        // scroll already in progress; anything else waits
                        // its turn so a message actually gets read instead
                        // of being restarted over and over before finishing.
                        const statusSig = activityLog
                            .filter(e => STATUS_CATS.includes(e.category))
                            .map(e => e.msg).join('|');
                        const urgentChanged = tickerTrack.dataset.lastStatusSig !== statusSig;
                        tickerTrack.dataset.lastStatusSig = statusSig;

                        if (tickerTrack.dataset.lastText !== text) {
                            tickerTrack.dataset.pendingText = text;
                            const restartedAt = parseFloat(tickerTrack.dataset.restartedAt || '0');
                            const durationMs = parseFloat(tickerTrack.dataset.durationMs || '0');
                            const passDone = !restartedAt || (Date.now() - restartedAt) >= durationMs;

                            if (urgentChanged || passDone) {
                                if (tickerTrack._zzPendingTimer) {
                                    clearTimeout(tickerTrack._zzPendingTimer);
                                    tickerTrack._zzPendingTimer = null;
                                }
                                applyTickerText(tickerWrap, tickerTrack, text);
                            } else if (!tickerTrack._zzPendingTimer) {
                                // Let the current pass finish, then apply
                                // whatever the latest pending text is by
                                // then (not necessarily this exact one —
                                // more may have arrived in the meantime).
                                const remaining = durationMs - (Date.now() - restartedAt);
                                tickerTrack._zzPendingTimer = setTimeout(() => {
                                    tickerTrack._zzPendingTimer = null;
                                    applyTickerText(tickerWrap, tickerTrack, tickerTrack.dataset.pendingText);
                                }, Math.max(250, remaining));
                            }
                        }
                        tickerWrap.style.display = 'block';
                    } else {
                        tickerWrap.style.display = 'none';
                    }
                }

                // --- ORDER REFUSAL BANNER (visible from the 1st refusal) ---
                const refusalBanner = document.getElementById('refusal_banner');
                if (refusalBanner) {
                    if (d.last_refusal && d.last_refusal.code) {
                        const r = d.last_refusal;
                        refusalBanner.textContent = `⚠️ ORDER REFUSED (${r.count}/3): ${r.code} on ${r.asset}${r.hint ? ' — ' + r.hint : ''}`;
                        refusalBanner.style.display = 'block';
                    } else {
                        refusalBanner.style.display = 'none';
                    }
                }

                // --- ENGINE ALERTS: priority-ordered popups ---
                // alert() blocks the whole page, so when several new popup-
                // worthy messages land in the same poll tick, they used to
                // fire in whatever order the engine's array happened to list
                // them — meaning a hard stop could show ahead of the Friday
                // close warning even though Friday should never be made to
                // wait. Fixed by collecting everything NEW this tick first,
                // sorting it by priority, then showing it in that order.
                // Tier 1 (highest): the Friday close warning — time-sensitive,
                //   never delayed behind anything else.
                // Tier 2: hard stops — insufficient funds, max levels, 3
                //   refusals in a row, trial expired.
                // (Anything else never pops up at all — those are the
                // passive, no-popup ones: low payout, the refusal banner,
                // Smart Stake's trim summary, etc.)
                if (d.alerts && Array.isArray(d.alerts) && d.alerts.length > 0) {
                    const newPopups = d.alerts
                        .filter(msg => !shownEngineAlerts.has(msg))
                        .filter(msg => msg.includes('🚨') || msg.includes('🛑') || msg.includes('🔒'))
                        .map(msg => ({
                            msg,
                            tier: msg.includes('FRIDAY CLOSE WARNING') ? 1 : 2
                        }))
                        .sort((a, b) => a.tier - b.tier);

                    newPopups.forEach(({ msg }) => {
                        shownEngineAlerts.add(msg);
                        playAlertSound('danger');
                        alert(msg);
                    });
                }

                // --- 10-Second Stability Counter Logic ---
                if (isBelowMinimum) {
                    payoutStableSeconds = 0;
                } else if (liveApiPayout >= minP) {
                    payoutStableSeconds++;
                }

                // --- How long has payout been continuously low? ---
                // Reset the instant it recovers even briefly — this has to be
                // a clean, unbroken 10 minutes below minimum before auto-switch
                // is allowed to even consider jumping elsewhere.
                if (isBelowMinimum) {
                    if (payoutLowSince === 0) payoutLowSince = Date.now();
                } else {
                    payoutLowSince = 0;
                }

                if (!d.is_running) {
                    if (goalReachedAlerted) {
                        modeEl.innerText = "GOAL REACHED";
                        modeEl.style.color = "#00ff88";
                        if (watchEl) watchEl.innerText = "BOT STOPPED";
                    } else {
                        modeEl.innerText = "OFFLINE";
                        modeEl.style.color = "#ff4d4d";
                        if (watchEl) watchEl.innerText = "BOT STOPPED";
                    }
                }
                else if (!d.is_connected) {
                    // is_connected alone looks the same whether this session has
                    // never synced yet OR it WAS connected and just lost the
                    // connection (real network drop) — confirmed by live testing
                    // that a genuine network loss was showing "AWAITING SYNC..."
                    // here, which is misleading once a session was already up.
                    // d.ever_connected (set server-side, survives a page reload)
                    // tells the two apart.
                    if (d.ever_connected) {
                        modeEl.innerText = "RECONNECTING";
                        modeEl.style.color = "#ff4d4d";
                        if (watchEl) watchEl.innerText = "CONNECTION LOST — RECONNECTING...";
                    } else if (d.sync_failed) {
                        modeEl.innerText = "SYNC FAILED";
                        modeEl.style.color = "#ff4d4d";
                        if (watchEl) watchEl.innerText = "COULD NOT CONNECT — RETRYING...";
                    } else {
                        modeEl.innerText = "READY";
                        modeEl.style.color = "#ffcc00";
                        if (watchEl) watchEl.innerText = "AWAITING SYNC...";
                    }
                }
                else if (d.smart_stake_awaiting_setup) {
                    // Connected, but deliberately holding — Smart Stake is
                    // toggled on and hasn't been Affirmed yet, so the engine
                    // refuses to place any trade until it is. Shown with its
                    // own distinct state so it's never mistaken for ACTIVE.
                    modeEl.innerText = "SMART STAKE SETUP";
                    modeEl.style.color = "#ffcc00";
                    if (watchEl) watchEl.innerText = "FINISH & AFFIRM SMART STAKE TO START TRADING";
                }
                else if (d.is_paused || isBelowMinimum) {
                    let isWaitingToStabilize = (!isBelowMinimum && d.is_paused && payoutStableSeconds < 10);
                    let reason = isBelowMinimum ? "LOW PAYOUT" : (isWaitingToStabilize ? "STABILIZING" : "READY");
                    
                    modeEl.innerText = reason;
                    modeEl.style.color = "#ffcc00";
                    
                    const autoSwitchEnabled = document.getElementById('autoswitch_toggle')?.checked !== false;

                    // FIX (2026-12-30): a pause for "this asset doesn't offer
                    // this expiry" (IncorrectExpTime) is a DIFFERENT pause
                    // reason from low payout — isBelowMinimum stays false for
                    // it, since payout itself is usually fine. The AUTO ASSET
                    // SWITCH block below used to be gated on isBelowMinimum
                    // alone, so this pause reason never triggered a rescan at
                    // all, despite the engine's own pause message promising
                    // "it'll now skip this asset+expiry combo and try another
                    // asset" — nothing was actually wired up to do that. This
                    // is exactly what left the bot stuck on AUDCAD_otc after
                    // 23:00:10 in the Dec 29-30 session: one real auto-switch
                    // (payout-driven) happened, then it landed on an asset
                    // that refused the configured expiry, and from then on
                    // every later low-payout dip got a pause/resume cycle but
                    // never another switch attempt.
                    const pausedForBadExpiry = !!(d.is_paused && d.last_refusal && d.last_refusal.code === 'IncorrectExpTime');

                    if (isWaitingToStabilize) {
                        if (watchEl) watchEl.innerText = `CONFIRMING STABILITY (${10 - payoutStableSeconds}s)...`;
                    } else if (pausedForBadExpiry && autoSwitchEnabled) {
                        if (watchEl) watchEl.innerText = `ASSET DOESN'T SUPPORT THIS EXPIRY — LOOKING FOR ANOTHER ASSET...`;
                    } else if (isBelowMinimum && !autoSwitchEnabled) {
                        if (watchEl) watchEl.innerText = `LOW PAYOUT — AUTO-SWITCH OFF, WAITING...`;
                    } else if (isBelowMinimum && payoutLowSince > 0) {
                        const remainMs = AUTO_SWITCH_WAIT_MS - (Date.now() - payoutLowSince);
                        if (remainMs > 0) {
                            const remainMin = Math.floor(remainMs / 60000);
                            const remainSec = Math.floor((remainMs % 60000) / 1000);
                            if (watchEl) watchEl.innerText = `LOW PAYOUT — AUTO-SWITCH IN ${remainMin}:${String(remainSec).padStart(2, '0')}`;
                        } else {
                            if (watchEl) watchEl.innerText = `LOW PAYOUT — LOOKING FOR BETTER ASSET...`;
                        }
                    } else {
                        if (watchEl) watchEl.innerText = `READY (STAKE: $${nextStake})`;
                    }
                    
                    if (isBelowMinimum) {
                        if (minIn) { minIn.style.background = "#ffcc00"; minIn.style.color = "black"; }
                        // Distinct action from a real human PAUSE click — this
                        // fires automatically when payout drops, not from a
                        // person pressing the button. Using the same 'PAUSE'
                        // action as a manual click caused the engine to
                        // wrongly mark it manual_pause=True, which then
                        // blocked AUTO_RESUME from ever clearing it later,
                        // even once payout genuinely recovered.
                        if (!d.is_paused && !payoutAlerted) fetch(API_URL, { method: "POST", body: JSON.stringify({action: 'AUTO_PAUSE'}) });
                    }

                    // --- AUTO ASSET SWITCH ---
                    // Gives the ORIGINAL asset a full 10 minutes of being
                    // continuously below minimum before even considering
                    // jumping elsewhere — a brief dip doesn't trigger this,
                    // only a payout that genuinely isn't coming back soon.
                    // Once that 10-minute mark passes, look at every other
                    // pair in the SAME category (pinned at sync time — OTC
                    // stays OTC, non-OTC stays non-OTC) and jump to whichever
                    // one already has an acceptable payout right now.
                    // Throttled to once every 5s after that so this doesn't
                    // hammer the engine every single 1s poll while nothing
                    // better exists yet. Silently does nothing if manually
                    // paused (engine double-checks this too) or if the
                    // page's asset-list panel isn't open/visible to scrape.
                    // Demo-only for now — on live we trust the websocket
                    // payout directly and haven't built a live-safe way
                    // to scan other assets without DOM-scraping yet.
                    // Gated on the AS (Auto-Switch) toggle — some people
                    // only ever want to trade one specific asset and
                    // would rather just sit paused than have the bot
                    // wander off to a different pair.
                    //
                    // FIX (2026-12-30): now also runs for pausedForBadExpiry,
                    // not just isBelowMinimum — a bad-expiry pause skips the
                    // whole 10-minute "give it a chance to recover" wait,
                    // since there's nothing to wait for: PocketOption will
                    // refuse that exact asset+duration combo every time, so
                    // there's no reason to sit on it. Still throttled by the
                    // same 5s lastAutoSwitchAttempt gate either way.
                    const nowTs = Date.now();
                    const waitedLongEnough = payoutLowSince > 0 && (nowTs - payoutLowSince) >= AUTO_SWITCH_WAIT_MS;
                    if ((isBelowMinimum || pausedForBadExpiry) && autoSwitchEnabled && d.is_demo !== false && (waitedLongEnough || pausedForBadExpiry) && !d.manual_pause && syncedCategoryIsOtc !== null && (nowTs - lastAutoSwitchAttempt) > 5000) {
                            lastAutoSwitchAttempt = nowTs;

                            // The list has to actually be OPENED before there's
                            // anything in scrapeAssetList() to scan at all — this
                            // was the bug: candidates were only ever read from
                            // whatever happened to already be in the DOM, which
                            // is normally nothing (closed), so this silently
                            // never found anything and got permanently stuck.
                            let weOpenedItForScan = false;
                            // Fix (2026-12-25): if the opener isn't found, this used
                            // to just silently do nothing — no console warning, no
                            // on-panel sign, nothing. The scan would sit "LOOKING FOR
                            // BETTER ASSET..." forever with zero way to tell that from
                            // "genuinely found nothing yet". Now it's logged AND
                            // surfaced on the panel, distinct from the normal case.
                            let assetListOpenFailed = false;
                            if (scrapeAssetList().length === 0) {
                                const opener = document.querySelector('a.pair-number-wrap');
                                if (opener) {
                                    opener.click();
                                    weOpenedItForScan = true;
                                    // Same settle wait as the payout guard above —
                                    // the page's own numbers lag right after opening.
                                    await new Promise(r => setTimeout(r, LIST_SETTLE_MS));
                                } else {
                                    assetListOpenFailed = true;
                                    console.warn('⚠️ Auto-switch scan: asset-list opener (a.pair-number-wrap) not found on page — cannot scan for a better asset.');
                                }
                            }

                            const candidates = scrapeAssetList()
                                .filter(c => c.isOtc === syncedCategoryIsOtc)
                                .filter(c => c.payout >= minP)
                                .filter(c => c.label.toUpperCase().replace(' OTC', '') !== tradedBase)
                                .sort((a, b) => b.payout - a.payout);

                            if (candidates.length > 0) {
                                const best = candidates[0];
                                console.log(`🔀 Proposing auto-switch: ${tradedBase} (${liveApiPayout}%) -> ${best.label} (${best.payout}%)`);
                                try {
                                    const resp = await (await fetch(API_URL, { method: "POST", body: JSON.stringify({ action: 'AUTO_SWITCH_ASSET', asset: best.label }) })).json();
                                    // Keep the panel's own asset box in sync so
                                    // the next poll's tradedBase/currentAsset
                                    // reflect what the engine actually switched
                                    // to, instead of going stale.
                                    if (resp && resp.status === 'ok' && resp.active_asset) {
                                        // BUG FIX 2026-12-29: without this, payoutAlerted
                                        // stays true forever after the FIRST auto-switch
                                        // this session (it's only ever set back to false
                                        // here, on a manual switch, or on a fresh SYNC) —
                                        // which silently disables every auto-switch after
                                        // the first one. AUTO_PAUSE only fires when
                                        // !payoutAlerted (see the block above), and the
                                        // engine refuses AUTO_SWITCH_ASSET unless it's
                                        // already paused — so with payoutAlerted stuck
                                        // true, the second low-payout event of the
                                        // session never re-pauses, is_paused never goes
                                        // true again, and every later AUTO_SWITCH_ASSET
                                        // call gets "Not paused — nothing to do." back
                                        // (still status:'ok', just missing active_asset,
                                        // so this very block never even runs again,
                                        // which is why it looked like it had simply
                                        // stopped trying). Reset it here exactly like the
                                        // manual-switch button already does, so each
                                        // switch re-arms detection of a fresh low-payout
                                        // event on whatever asset we just landed on.
                                        payoutAlerted = false;
                                        const manualIn = document.getElementById('manual_asset');
                                        if (manualIn) manualIn.value = best.label;
                                        // Click-select the new asset on the page —
                                        // the list is already open from the scan
                                        // above, so this just picks the row; it
                                        // won't try to close it (weOpenedIt is its
                                        // own local flag, not ours), so our own
                                        // close below still runs either way.
                                        await selectAssetOnPage(best.label);
                                    }
                                } catch (e) {
                                    console.error('Auto-switch request failed:', e);
                                }
                            } else {
                                if (assetListOpenFailed) {
                                    console.log(`🔀 Auto-switch scan aborted — couldn't open the asset list to scan it.`);
                                    if (watchEl) watchEl.innerText = `LOW PAYOUT — COULDN'T OPEN ASSET LIST TO SCAN`;
                                } else {
                                    console.log(`🔀 Auto-switch scan found no better ${syncedCategoryIsOtc ? 'OTC' : 'non-OTC'} asset >= ${minP}% right now.`);
                                }
                            }

                            // Always close what we opened for scanning, whether
                            // or not a candidate was found — otherwise the panel
                            // is left sitting open over the BUY/SELL buttons.
                            if (weOpenedItForScan) closeAssetListIfOpen();
                    }
                }
                else {
                    modeEl.innerText = "ACTIVE";
                    modeEl.style.color = "#00ff88";
                    if (watchEl) watchEl.innerText = (d.last_trade && d.last_trade.asset) ? d.last_trade.asset.toUpperCase() : "HUNTING SIGNALS...";
                    if (minIn) { minIn.style.background = "#000"; minIn.style.color = "#00ff88"; }
                }

                // Auto-resume fires only after 10 full seconds of complete network stability
                // Sends AUTO_RESUME so engine knows NOT to clear manual_pause flag
                if (d.is_running && d.is_paused && !isBelowMinimum && payoutStableSeconds >= 10) {
                    payoutAlerted = false;
                    fetch(API_URL, { method: "POST", body: JSON.stringify({action: 'AUTO_RESUME'}) });
                }
                
                if (isBelowMinimum && d.is_running && !payoutAlerted) {
                    playAlertSound('danger');
                    payoutAlerted = true;
                }

                const vbEl = document.getElementById('ui_virtual_balance');
                if (vbEl) {
                    vbEl.innerText = `$${virtualBalance.toFixed(2)}`;
                    vbEl.style.color = virtualBalance <= 0 ? "#ff4d4d" : "#fff";
                }

                // --- SMART STAKE: keep panel/grid visibility and the
                // read-only ratio boxes in sync with the engine's own state
                // (covers a page reload mid-session, not just the moment
                // SYNC/Affirm were clicked). ---
                const ssPanel = document.getElementById('smart_stake_panel');
                const ssGrid = document.getElementById('multiplier_grid');
                if (ssPanel && ssGrid) {
                    if (d.smart_stake_enabled && !d.smart_stake_affirmed) {
                        ssPanel.style.display = 'block';
                        ssGrid.style.display = 'none';
                    } else if (d.smart_stake_enabled && d.smart_stake_affirmed) {
                        ssPanel.style.display = 'none';
                        ssGrid.style.display = 'grid';
                        // Show the computed ratios on a read-only overlay, never on
                        // the real .mult-input elements — those keep whatever you
                        // manually typed, untouched, so turning Smart Stake off
                        // later always comes back to your own numbers, not these.
                        if (Array.isArray(d.multipliers)) {
                            document.querySelectorAll('.mult-input').forEach((inp, idx) => {
                                inp.disabled = true;
                                // Fixed 2026-12-30: `color: transparent` alone
                                // was NOT actually hiding the real input in
                                // every case — Chrome can still paint a
                                // disabled/autofilled number input's text (and
                                // its native spin-button arrows) using its own
                                // internal fill color, which color:transparent
                                // doesn't override, letting the real "1.00"
                                // value show through right next to the overlay
                                // number on boxes 11-20 (new this session, so
                                // more likely to get autofill-guessed). opacity
                                // hides the WHOLE element — text, background,
                                // spin buttons, any autofill tint — with
                                // nothing left that can show through, while the
                                // overlay span (painted after it, position:
                                // absolute) stays fully visible on top.
                                inp.style.color = 'transparent';
                                inp.style.opacity = '0';
                                const disp = document.getElementById(`m_ssdisplay_${idx}`);
                                if (disp && d.multipliers[idx] !== undefined) {
                                    disp.textContent = Number(d.multipliers[idx]).toFixed(2);
                                    disp.style.display = 'block';
                                }
                            });
                        }
                    } else {
                        ssPanel.style.display = 'none';
                        ssGrid.style.display = 'grid';
                        document.querySelectorAll('.mult-input').forEach(inp => { inp.disabled = false; inp.style.color = '#fff'; inp.style.opacity = '1'; });
                        document.querySelectorAll('[id^="m_ssdisplay_"]').forEach(disp => { disp.style.display = 'none'; });
                    }
                }

                // The grid holds up to 20 boxes now (2026-12-29) — never hidden/
                // shrunk once unlocked, same as before. LEVELS only matters for
                // the red END mark below: it tells us which box index is "one
                // past" whatever LEVELS currently allows, so that box can still
                // be shown (lit green, same as always) with an END warning on
                // it, instead of being hidden entirely.
                let liveLevels = parseInt(document.getElementById('ss_levels')?.value);
                if (isNaN(liveLevels) || liveLevels < 2) liveLevels = 2;
                if (liveLevels > 21) liveLevels = 21;

                // Smart Stake needs liveLevels - 1 boxes to have somewhere to
                // display its overlay — auto-unlock enough of the wheel for
                // that even if the user never clicked "+" themselves (rounded
                // up to the nearest pair, same granularity "+" moves in).
                const boxesNeeded = Math.min(20, Math.ceil((liveLevels - 1) / 2) * 2);
                if (boxesNeeded > unlockedBoxCount) {
                    unlockedBoxCount = boxesNeeded;
                    applyUnlockedBoxCount();
                }

                // Wheel auto-scroll: bring whichever box is in play (CURRENT or
                // NEXT) into view inside the fixed-height scroll container,
                // instead of leaving the trader to scroll down manually mid-run
                // to see where the ladder actually is. On a fresh cycle (a win,
                // or a brand-new SYNC resetting current_step back to 0) scroll
                // back to the top so box 1/2 are what's visible again, same as
                // the very start of a session.
                // Fixed 2026-12-29: scrollIntoView({block:'nearest'}) on just
                // the CURRENT box only guarantees THAT box is visible — on a
                // deep loss streak it could end up pinned at the very bottom
                // edge of the viewport, pushing the NEXT (green, about-to-be-
                // used) box below the fold, exactly backwards from the point
                // of the spotlight. Now it anchors on whichever of the two is
                // EARLIER (current if it exists, else next) and scrolls it to
                // the TOP of the viewport instead — since current and next
                // are always at most one row apart and the container shows 5
                // rows, anchoring the earlier one at the top guarantees the
                // later one is still inside the visible window underneath it.
                const scrollWrap = document.getElementById('multiplier_scroll');
                if (scrollWrap) {
                    if (d.current_step === 0 && lastSeenStep !== 0) {
                        scrollWrap.scrollTo({ top: 0, behavior: 'smooth' });
                    } else if (d.is_running && d.current_step > 0) {
                        const anchorIdx = Math.min(19, d.current_step - 1); // CURRENT box (NEXT is always right after it)
                        const anchorBox = document.getElementById(`box_container_${anchorIdx}`);
                        if (anchorBox) {
                            const wrapRect = scrollWrap.getBoundingClientRect();
                            const boxRect = anchorBox.getBoundingClientRect();
                            const delta = boxRect.top - wrapRect.top;
                            // Only move if it's not already at (or past) the top —
                            // avoids a tiny jitter/re-scroll fight every poll tick
                            // once it's already correctly positioned.
                            if (Math.abs(delta) > 2) {
                                scrollWrap.scrollTo({ top: scrollWrap.scrollTop + delta, behavior: 'smooth' });
                            }
                        }
                    }
                }
                lastSeenStep = d.current_step;

                document.querySelectorAll('.m-box').forEach((box, index) => {
                    const input = document.getElementById(`m_${index}`);
                    const rawVal = parseFloat(input ? input.value : 1);
                    const cDot = document.getElementById(`m_current_${index}`);
                    const endMark = document.getElementById(`m_end_${index}`);

                    // Added 2026-12-29: while Smart Stake is actually driving
                    // (affirmed), the REAL .mult-input boxes are disabled and
                    // often just plain empty — you never typed a manual
                    // number into most of them, Smart Stake's own overlay is
                    // what's shown instead. Reading that empty real value as
                    // "val <= 0" below used to paint a dim reddish border on
                    // any box you hadn't personally typed into, even though
                    // Smart Stake had already worked out a perfectly good,
                    // positive stake for it — a false "something's wrong
                    // here" signal with nothing actually wrong. Smart Stake
                    // math always produces a positive multiplier by
                    // construction, so once it's affirmed, treat every box
                    // as valid for coloring purposes and let the overlay
                    // number (not this invisible one) be the only thing you
                    // actually read.
                    const smartStakeActive = !!(d.smart_stake_enabled && d.smart_stake_affirmed);
                    const val = smartStakeActive ? 1 : rawVal;

                    // NEXT (green): the box whose multiplier would be used if the
                    // trade in play right now also loses — unchanged from before,
                    // not restricted to "real" boxes. When the bot is playing its
                    // very last configured step (current_step === levels - 1), this
                    // naturally lands one box past what LEVELS actually allows —
                    // which is exactly the box the END mark belongs on. At the
                    // absolute max (levels=21), current_step can reach 20, which is
                    // one past the last box index (19) — nothing lights up at all,
                    // same as "there's nothing left to warn about."
                    const isNext = (index === d.current_step && d.is_running);
                    // CURRENT: the box whose multiplier was already applied to
                    // produce the stake currently in play. Doesn't exist as a BOX
                    // at Step 0 (pure base stake, no multiplier used yet) — that
                    // case is handled separately below, on the Stake field itself.
                    const isCurrent = (d.current_step > 0 && index === d.current_step - 1 && d.is_running);
                    // END: this green (NEXT) box is one step past the last real
                    // level LEVELS currently allows — i.e. the trade in play right
                    // now (current_step === levels - 1) is the last one the bot can
                    // actually afford, so if it loses too, it just ends here.
                    const isEnd = (isNext && d.current_step === liveLevels - 1);

                    if (isNext) {
                        if (val <= 0) {
                            box.style.borderColor = "#ff4d4d";
                            box.style.background = "rgba(255,77,77,0.2)";
                            box.style.boxShadow = "0 0 10px rgba(255,77,77,0.4)";
                        } else {
                            box.style.borderColor = "#00ff88";
                            box.style.background = "rgba(0,255,136,0.15)";
                            box.style.boxShadow = "0 0 10px rgba(0,255,136,0.2)";
                        }
                    } else {
                        box.style.borderColor = (val <= 0) ? "#442222" : "#222";
                        box.style.background = "#111";
                        box.style.boxShadow = "none";
                    }

                    // Current step: a blinking blue "C" beside the number, not a
                    // border/background change — the box's own color is only ever
                    // about NEXT (and whether its value is usable).
                    if (cDot) cDot.style.display = isCurrent ? "inline" : "none";
                    if (endMark) endMark.style.display = isEnd ? "inline" : "none";
                });

                // Step 0 special case: there's no box for "current" yet (nothing's
                // been applied), so the blinking indicator goes beside the Stake
                // field itself instead.
                const stakeDot = document.getElementById('stake_current_dot');
                if (stakeDot) {
                    stakeDot.style.display = (d.is_running && d.current_step === 0) ? "inline-block" : "none";
                }

                const pBtn = document.getElementById('pause_btn');
                if (pBtn) {
                    pBtn.style.display = d.is_running ? "block" : "none";
                    pBtn.innerText = d.is_paused ? "RESUME" : "PAUSE";
                    pBtn.style.background = d.is_paused ? "#00ff88" : "#ffcc00";
                }

                // Switch-asset icon: only clickable while the bot is actually
                // paused — whether that pause was automatic (low payout) or
                // manual (user hit pause). Greyed out and inert otherwise.
                const switchBtn = document.getElementById('switch_asset_btn');
                if (switchBtn) {
                    const canSwitch = d.is_running && d.is_paused;
                    switchBtn.style.color = canSwitch ? "#00ff88" : "#444";
                    switchBtn.style.cursor = canSwitch ? "pointer" : "not-allowed";
                }
            }
        } catch (e) {
            const modeEl = document.getElementById('ui_mode');
            const watchEl = document.getElementById('ui_watching');
            if (modeEl && !disconnectedAlerted) {
                modeEl.innerText = "OFFLINE";
                modeEl.style.color = "#ff4d4d";
                if (watchEl) watchEl.innerText = "ENGINE DISCONNECTED";
                disconnectedAlerted = true;
            }
            // The engine itself is unreachable — nothing below is current
            // anymore, so don't leave stale info sitting on screen looking
            // live. Hide the ticker and the refusal banner rather than
            // freezing them at whatever they last showed.
            const tickerWrapEl = document.getElementById('activity_ticker_wrap');
            if (tickerWrapEl) tickerWrapEl.style.display = 'none';
            activityLog = [];
            const tickerTrackEl = document.getElementById('activity_ticker_track');
            if (tickerTrackEl) {
                // Also clear the "let it finish" bookkeeping, so reconnecting
                // doesn't wait out a pass timer left over from before the
                // drop, or apply text queued up right before it happened.
                if (tickerTrackEl._zzPendingTimer) {
                    clearTimeout(tickerTrackEl._zzPendingTimer);
                    tickerTrackEl._zzPendingTimer = null;
                }
                delete tickerTrackEl.dataset.lastText;
                delete tickerTrackEl.dataset.lastStatusSig;
                delete tickerTrackEl.dataset.restartedAt;
                delete tickerTrackEl.dataset.durationMs;
            }
            const refusalBannerEl = document.getElementById('refusal_banner');
            if (refusalBannerEl) refusalBannerEl.style.display = 'none';
        }
    }, 1000);

    // --- BUTTON ACTIONS ---
    document.getElementById('sync').onclick = async () => {
        const startAssetValue = document.getElementById('manual_asset').value;
        // Click-select the asset on the page itself before syncing, so the
        // chart is genuinely loaded on it from the start. Harmless to do
        // on live too (just puts the right chart on screen); the engine's
        // own payout/auto-switch logic still only relies on this for demo.
        //
        // The return value used to be ignored, so a typo'd/nonexistent asset
        // (e.g. "EURUD" instead of "EURUSD") still sent SYNC through to the
        // engine — the chart never actually switched, the engine happily
        // accepted the asset string with no validation of its own, and the
        // bot just sat at ACTIVE forever producing zero trades with no
        // explanation anywhere. Checking it here and refusing to sync
        // catches that at the door instead.
        const assetFound = await selectAssetOnPage(startAssetValue);
        if (!assetFound) {
            alert(`Could not find "${startAssetValue}" in Pocket Option's asset list. Check the spelling ` +
                  `(e.g. EURUSD for a real pair, EURUSD_otc for OTC) and make sure it's currently listed, then try again.`);
            return;
        }
        const payload = {
            action: 'SYNC',
            asset: startAssetValue,
            ssid: (capturedSsid && !ssidManualEdit) ? capturedSsid : document.getElementById('token').value.trim(),
            funds_to_risk: parseFloat(document.getElementById('funds_to_risk').value),
            base_amount: parseFloat(document.getElementById('base').value),
            daily_goal: parseFloat(document.getElementById('daily_goal').value),
            min_payout: parseInt(document.getElementById('min_payout').value),
            duration: parseInt(document.getElementById('expiry').value),
            chart_tf: parseInt(document.getElementById('tf').value),
            multipliers: Array.from(document.querySelectorAll('.mult-input')).map(i => {
                const v = parseFloat(i.value);
                return isNaN(v) ? 1.0 : v;
            }),
            smart_stake_enabled: document.getElementById('smart_stake_toggle').checked
        };
        let reply = null;
        try {
            const res = await fetch(API_URL, { method: "POST", body: JSON.stringify(payload) });
            reply = await res.json().catch(() => null);
        } catch (e) {
            alert("Could not reach the bot. Is it running?");
            return;
        }
        if (reply && reply.status === "error") {
            alert(reply.message || "The bot refused this request.");
            return;
        }
        saveCurrentData(payload);
        goalReachedAlerted = outOfFundsAlerted = payoutAlerted = false;
        payoutStableSeconds = 0;

        // Smart Stake: a fresh SYNC always needs the questionnaire re-filled
        // and re-Affirmed (locking only happens via Affirm, never at SYNC
        // itself) — show it in place of the multiplier grid whenever the
        // toggle is on.
        if (payload.smart_stake_enabled) {
            document.getElementById('ss_base_mirror').value = document.getElementById('base').value;
            document.getElementById('ss_funds_mirror').value = document.getElementById('funds_to_risk').value;
            document.getElementById('ss_min_payout_mirror').value = document.getElementById('min_payout').value;
            document.getElementById('ss_error').innerText = '';
            document.getElementById('smart_stake_panel').style.display = 'block';
            document.getElementById('multiplier_grid').style.display = 'none';
        } else {
            document.getElementById('smart_stake_panel').style.display = 'none';
            document.getElementById('multiplier_grid').style.display = 'grid';
            document.querySelectorAll('.mult-input').forEach(i => { i.disabled = false; i.style.color = '#fff'; i.style.opacity = '1'; });
            document.querySelectorAll('[id^="m_ssdisplay_"]').forEach(disp => { disp.style.display = 'none'; });
        }
    };

    // Fixed vs Live Ladder — only show the Option A/B sub-choice for Live.
    document.querySelectorAll('input[name="ss_ladder_mode"]').forEach(radio => {
        radio.addEventListener('change', () => {
            const isLive = document.querySelector('input[name="ss_ladder_mode"]:checked').value === 'LIVE';
            document.getElementById('ss_profit_mode_wrap').style.display = isLive ? 'flex' : 'none';
        });
    });

    // --- SMART STAKE LIVE VALIDATION (as-you-type red box) ---
    // Mirrors the engine's own checks so a bad number is flagged before
    // Affirm is even clicked. The engine's SMART_STAKE_AFFIRM response is
    // still the final authority — this is just faster feedback.
    function validateSmartStakeFields() {
        const baseEl = document.getElementById('ss_base_mirror');
        const fundsEl = document.getElementById('ss_funds_mirror');
        const payoutEl = document.getElementById('ss_min_payout_mirror');
        const base = parseFloat(baseEl.value);
        const funds = parseFloat(fundsEl.value);
        const payout = parseFloat(payoutEl.value);

        const flag = (el, bad) => {
            el.style.borderColor = bad ? "#ff4d4d" : "#444";
            el.style.boxShadow = bad ? "0 0 6px rgba(255,77,77,0.5)" : "none";
        };

        const baseBad = isNaN(base) || base < 1 || base > 20000;
        const payoutBad = isNaN(payout) || payout <= 0 || payout >= 100;
        // Funds to Risk is "bad" either on its own (not a positive number) or
        // relative to Base Stake (can't even afford Step 0).
        const fundsBad = isNaN(funds) || funds <= 0 || (!baseBad && funds < base);

        flag(baseEl, baseBad);
        flag(fundsEl, fundsBad);
        flag(payoutEl, payoutBad);

        return !baseBad && !fundsBad && !payoutBad;
    }
    ['ss_base_mirror', 'ss_funds_mirror', 'ss_min_payout_mirror'].forEach(id => {
        document.getElementById(id).addEventListener('input', validateSmartStakeFields);
    });

    document.getElementById('ss_affirm').onclick = async () => {
        const errEl = document.getElementById('ss_error');
        errEl.innerText = '';

        const levels = parseInt(document.getElementById('ss_levels').value);
        if (isNaN(levels) || levels < 2 || levels > 21) {
            errEl.innerText = "Levels must be between 2 and 21.";
            return;
        }
        // Make sure enough boxes are unlocked for the overlay this Affirm is
        // about to populate, same rounding the auto-unlock in the STATUS poll
        // uses — otherwise a high LEVELS pick could affirm fine but have
        // nowhere on the wheel to actually show some of its ratios until the
        // next poll tick catches up.
        const boxesForAffirm = Math.min(20, Math.ceil((levels - 1) / 2) * 2);
        if (boxesForAffirm > unlockedBoxCount) {
            unlockedBoxCount = boxesForAffirm;
            applyUnlockedBoxCount();
        }
        const mode = document.querySelector('input[name="ss_ladder_mode"]:checked').value;
        let profitMode = null;
        if (mode === 'LIVE') {
            const checked = document.querySelector('input[name="ss_profit_mode"]:checked');
            if (!checked) {
                errEl.innerText = "Choose whether Live Ladder should strictly use Funds to Risk or use profit as it builds.";
                return;
            }
            profitMode = checked.value;
        }
        if (!validateSmartStakeFields()) {
            errEl.innerText = "Fix the highlighted field(s) above before affirming.";
            return;
        }

        const base = parseFloat(document.getElementById('ss_base_mirror').value);
        const funds = parseFloat(document.getElementById('ss_funds_mirror').value);
        const payout = parseFloat(document.getElementById('ss_min_payout_mirror').value);

        let reply = null;
        try {
            const res = await fetch(API_URL, { method: "POST", body: JSON.stringify({
                action: 'SMART_STAKE_AFFIRM',
                levels, mode, profit_mode: profitMode,
                base_amount: base, funds_to_risk: funds, min_payout: payout
            }) });
            reply = await res.json().catch(() => null);
        } catch (e) {
            errEl.innerText = "Could not reach the bot. Is it running?";
            return;
        }
        if (!reply || reply.status === "error") {
            // Something's actually wrong/invalid — this is the case that
            // should interrupt you, so it pops up rather than sitting as
            // quiet inline text you could miss.
            alert((reply && reply.message) ? reply.message : "The bot refused this request.");
            return;
        }

        // Affirmed — keep the main Base Stake / Funds to Risk / Min Payout
        // boxes in sync with what just got locked in, swap back to the
        // multiplier grid (disabled, with a read-only overlay showing the
        // computed ratios straight from the reply so there's no one-second
        // lag waiting on the next STATUS poll) — the real .mult-input values
        // underneath are never touched, so your manually-typed numbers are
        // still there the moment Smart Stake is turned off again.
        document.getElementById('base').value = base;
        document.getElementById('funds_to_risk').value = funds;
        document.getElementById('min_payout').value = payout;
        document.getElementById('smart_stake_panel').style.display = 'none';
        document.getElementById('multiplier_grid').style.display = 'grid';
        if (reply.multipliers) {
            document.querySelectorAll('.mult-input').forEach((inp, idx) => {
                inp.disabled = true;
                // Same opacity fix as the STATUS poll block above (2026-12-30)
                // — this is the immediate post-Affirm paint, before the first
                // STATUS poll even lands, so it needs the exact same fix or
                // the collision would flash here first regardless.
                inp.style.color = 'transparent';
                inp.style.opacity = '0';
                const disp = document.getElementById(`m_ssdisplay_${idx}`);
                if (disp && reply.multipliers[idx] !== undefined) {
                    disp.textContent = Number(reply.multipliers[idx]).toFixed(2);
                    disp.style.display = 'block';
                }
            });
        }
        // Affirm just affirms — no popup on a normal success (trimmed or
        // not), the ticker already carries that detail (worst case, and
        // which steps were trimmed if any). A popup now only happens above,
        // when the engine actually rejects the request.
    };

    document.getElementById('stop').onclick = () => fetch(API_URL, {method: "POST", body: JSON.stringify({action: 'STOP'})});

    document.getElementById('extend_trial').onclick = async () => {
        const pw = prompt("Enter your extension password:");
        if (!pw) return; // cancelled or left blank — do nothing
        try {
            const res = await fetch(API_URL, { method: "POST", body: JSON.stringify({ action: 'EXTEND_TRIAL', password: pw }) });
            const reply = await res.json().catch(() => null);
            alert(reply && reply.message ? reply.message : "No response from the bot. Is it running?");
        } catch (e) {
            alert("Could not reach the bot. Is it running?");
        }
    };
    document.getElementById('pause_btn').onclick = () => fetch(API_URL, {method: "POST", body: JSON.stringify({action: 'TOGGLE_PAUSE'})});

    document.getElementById('switch_asset_btn').onclick = async () => {
        const switchBtn = document.getElementById('switch_asset_btn');
        if (switchBtn.style.cursor !== "pointer") return; // not currently paused — inert

        const newAsset = document.getElementById('manual_asset').value;
        if (!newAsset) return;

        await selectAssetOnPage(newAsset);

        const res = await fetch(API_URL, {
            method: "POST",
            body: JSON.stringify({ action: 'SWITCH_ASSET', asset: newAsset })
        });
        const d = await res.json();

        if (d.status === "ok") {
            // Reset the stability counter — a fresh asset needs its own full
            // 10 seconds of confirmed-good payout before auto-resuming, not
            // whatever was left over from the asset we just switched away from.
            payoutStableSeconds = 0;
            payoutAlerted = false;
        } else if (d.message) {
            alert(d.message);
        }
    };

    // --- DRAG LOGIC ---
    let isDragging = false, offset = { x: 0, y: 0 };
    document.getElementById('drag_handle').onmousedown = (e) => { 
        isDragging = true; offset = { x: e.clientX - botUI.offsetLeft, y: e.clientY - botUI.offsetTop }; 
    };
    document.addEventListener('mousemove', (e) => { 
        if (isDragging) { botUI.style.left = (e.clientX - offset.x) + 'px'; botUI.style.top = (e.clientY - offset.y) + 'px'; } 
    });
    document.addEventListener('mouseup', () => isDragging = false);
};

initZigZagBot();
