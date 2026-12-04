/* Foto Scale extension, in every page (0.2.1): lets Foto Scale's own Devices page hand this extension its address
   and token when you press "Connect this browser's extension" there. It does nothing anywhere else.
   - It marks the page so Foto Scale can tell the extension is installed (html[data-foto-scale-extension]).
   - It passes on a connect request only from the page itself, and only for the address the page is open at.
   - The extension then asks you to confirm in its own settings page (a website cannot do that part), so a page
     pretending to be Foto Scale cannot quietly send your pictures somewhere else. */
(function () {
  "use strict";
  if (window.top !== window) return;
  const B = globalThis.browser || globalThis.chrome;
  try { document.documentElement.setAttribute("data-foto-scale-extension", B.runtime.getManifest().version); } catch (e) { return; }
  window.addEventListener("message", (ev) => {
    const d = ev.data;
    if (ev.source !== window || !d || d.type !== "foto-scale-connect") return;
    if (typeof d.address !== "string" || typeof d.token !== "string") return;
    let ok = false;
    try { ok = new URL(d.address).origin === location.origin; } catch (e) { ok = false; }
    if (!ok || !/^fs_[A-Za-z0-9_-]{8,}$/.test(d.token)) return;
    try { B.runtime.sendMessage({ type: "connect", address: location.origin, token: d.token }); } catch (e) { /* extension reloading */ }
  });
})();
