// ssid_hook.js  -  runs INSIDE the PocketOption page (world: MAIN) at document_start.
// It watches the page's own websocket for the login message  42["auth",{...}]
// and hands a copy to content_script.js. Nothing is sent anywhere else.
(function () {
    if (window.__zzSsidHook) return;          // safe if it gets injected twice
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
            } catch (e) { /* never break the page's own websocket */ }
            return originalSend.apply(this, arguments);
        };
    } catch (e) { /* ignore */ }
})();
