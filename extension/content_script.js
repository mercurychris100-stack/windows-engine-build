const API_URL = "http://localhost:5005/control";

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

    const botUI = document.createElement('div');
    botUI.id = 'zigzagbot_container';
    botUI.style.cssText = `position: fixed; top: 20px; left: 20px; width: 340px; background: #0a0a0a; color: white; font-family: sans-serif; padding: 12px; border: 1px solid #333; z-index: 2147483647; border-radius: 8px; box-shadow: 0px 10px 30px rgba(0,0,0,0.5); font-size: 11px; user-select: none;`;
    
    botUI.innerHTML = `
      <div id="drag_handle" style="cursor: move; background: #1a1a1a; margin: -12px -12px 12px -12px; padding: 5px; text-align: center; font-size: 9px; color: #00ff88; border-radius: 8px 8px 0 0; letter-spacing: 1px; opacity: 0.8; font-weight: bold;">::: ZIGZAG SNIPER :::</div>
     
      <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 12px;">
        <div>
            <h3 style="margin:0; color:#00ff88; font-size: 18px; line-height: 1;">ZIGZAG <span style="color:#fff; font-weight:100;">SNIPER</span></h3>
            <div id="ui_watching" style="font-size: 10px; color: #00ff88; font-family: monospace; font-weight: bold; margin-top:2px;">SELECT ASSET</div>
        </div>
        <div style="text-align: right;">
            <div id="ui_virtual_balance" style="color:#fff; font-weight:bold; font-size: 22px; line-height: 0.9;">$0.00</div>
            <div id="ui_mode" style="font-size: 8px; color: #ff4d4d; letter-spacing:1px; margin-top: 4px; font-weight: bold;">OFFLINE</div>
        </div>
      </div>

      <div style="background: #111; padding: 10px; border-radius: 6px; border: 1px solid #333; margin-bottom: 12px;">
        <input type="text" id="token" placeholder="SSID (filled in automatically)" style="width:94%; background:#000; color:#00ff88; border:1px solid #444; padding:6px; font-size: 10px; margin-bottom: 4px; border-radius: 4px; outline:none;">
        <div id="ssid_status" style="font-size:9px; color:#888; margin-bottom:8px; font-weight:bold;">🔑 waiting for the PocketOption login...</div>
        
        <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px;">
            <div><label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">ASSET <span id="switch_asset_btn" title="Switch asset" style="cursor:not-allowed; color:#444; font-weight:bold; font-size:11px; user-select:none; transition: color 0.2s ease;">⇄</span></label><input id="manual_asset" value="EURUSD_otc" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size: 10px; border-radius: 4px; outline:none;"></div>
            <div><label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">RISK $</label><input type="number" id="funds_to_risk" value="400" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size: 10px; border-radius: 4px; outline:none;"></div>
            <div><label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">GOAL $</label><input type="number" id="daily_goal" value="50" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size: 10px; border-radius: 4px; outline:none;"></div>
            
            <div><label style="font-size:9px; color:#ffcc00; display:block; font-weight:bold; margin-bottom:2px;">STAKE</label><input type="number" id="base" value="10" style="width:85%; background:#000; color:#fff; border:1px solid #444; padding:5px; font-size: 10px; border-radius: 4px; outline:none;"></div>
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
        <div style="margin-top:8px; display: flex; align-items: center; justify-content: flex-end;" title="When ON, the bot will hunt for a different asset with an acceptable payout if this one stays below your minimum too long. When OFF, it only pauses and waits on this asset.">
            <label style="font-size:9px; color:#ffcc00; margin-right:6px; font-weight:bold; cursor:pointer;" for="autoswitch_toggle">AUTO-SWITCH (AS)</label>
            <input type="checkbox" id="autoswitch_toggle" checked style="width:14px; height:14px; cursor:pointer; accent-color:#00ff88;">
        </div>
      </div>

      <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin-bottom: 12px;">
          ${Array.from({length: 10}).map((_, i) => `
              <div class="m-box" id="box_container_${i}" style="display:flex; align-items:center; background:#111; padding:4px; border-radius:4px; border:1px solid #222; transition: all 0.3s ease;">
                  <span style="font-size:8px; color:#666; width:15px;">${i + 1}</span>
                  <input type="number" step="0.1" id="m_${i}" class="mult-input" placeholder="1.0" style="width:100%; background:transparent; color:#fff; border:none; padding:4px; font-size:12px; text-align:center; font-weight:bold; outline:none;">
              </div>
          `).join('')}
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
    loadSavedData();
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

                // --- ENGINE ALERTS: Display alerts from engine state on screen ---
                if (d.alerts && Array.isArray(d.alerts) && d.alerts.length > 0) {
                    d.alerts.forEach(msg => {
                        // Only show critical stop alerts as popups — filter by emoji markers
                        // (🔒 = trial/license lock events, e.g. TRIAL EXPIRED)
                        if ((msg.includes('🚨') || msg.includes('🛑') || msg.includes('🔒')) && !shownEngineAlerts.has(msg)) {
                            shownEngineAlerts.add(msg);
                            playAlertSound('danger');
                            alert(msg);
                        }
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
                    modeEl.innerText = "OFFLINE";
                    modeEl.style.color = "#ff4d4d"; 
                    if (watchEl) watchEl.innerText = "BOT STOPPED";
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
                else if (d.is_paused || isBelowMinimum) {
                    let isWaitingToStabilize = (!isBelowMinimum && d.is_paused && payoutStableSeconds < 10);
                    let reason = isBelowMinimum ? "LOW PAYOUT" : (isWaitingToStabilize ? "STABILIZING" : "READY");
                    
                    modeEl.innerText = reason;
                    modeEl.style.color = "#ffcc00";
                    
                    const autoSwitchEnabled = document.getElementById('autoswitch_toggle')?.checked !== false;

                    if (isWaitingToStabilize) {
                        if (watchEl) watchEl.innerText = `CONFIRMING STABILITY (${10 - payoutStableSeconds}s)...`;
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
                        const nowTs = Date.now();
                        const waitedLongEnough = payoutLowSince > 0 && (nowTs - payoutLowSince) >= AUTO_SWITCH_WAIT_MS;
                        if (autoSwitchEnabled && d.is_demo !== false && waitedLongEnough && !d.manual_pause && syncedCategoryIsOtc !== null && (nowTs - lastAutoSwitchAttempt) > 5000) {
                            lastAutoSwitchAttempt = nowTs;

                            // The list has to actually be OPENED before there's
                            // anything in scrapeAssetList() to scan at all — this
                            // was the bug: candidates were only ever read from
                            // whatever happened to already be in the DOM, which
                            // is normally nothing (closed), so this silently
                            // never found anything and got permanently stuck.
                            let weOpenedItForScan = false;
                            if (scrapeAssetList().length === 0) {
                                const opener = document.querySelector('a.pair-number-wrap');
                                if (opener) {
                                    opener.click();
                                    weOpenedItForScan = true;
                                    // Same settle wait as the payout guard above —
                                    // the page's own numbers lag right after opening.
                                    await new Promise(r => setTimeout(r, LIST_SETTLE_MS));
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
                                console.log(`🔀 Auto-switch scan found no better ${syncedCategoryIsOtc ? 'OTC' : 'non-OTC'} asset >= ${minP}% right now.`);
                            }

                            // Always close what we opened for scanning, whether
                            // or not a candidate was found — otherwise the panel
                            // is left sitting open over the BUY/SELL buttons.
                            if (weOpenedItForScan) closeAssetListIfOpen();
                        }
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

                document.querySelectorAll('.m-box').forEach((box, index) => {
                    const input = document.getElementById(`m_${index}`);
                    const val = parseFloat(input ? input.value : 1);

                    if (index === d.current_step && d.is_running) {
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
                });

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
            })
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
