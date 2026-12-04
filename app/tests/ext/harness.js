/* Runs the extension's real background.js in Node with stand-in browser APIs, against a real Foto Scale.
   node harness.js '<json>'   {ns: "chrome"|"browser", ext: dir, storage: {...}, preset: {...}|null,
                               click: {menuItemId, srcUrl, pageUrl}, tab: {...}, blobData: "data:..."}
   Prints one JSON line: what the menu holds, what was sent, notifications, badges, storage. */
"use strict";
const fs = require("fs"), path = require("path"), vm = require("vm");
const cfg = JSON.parse(process.argv[2]);
const out = { menus: [], notifications: [], badges: [], scripting: [], fetches: [] };
const store = Object.assign({}, cfg.storage || {});
const listeners = {};
function ev(name) { return { addListener: (f) => { (listeners[name] = listeners[name] || []).push(f); } }; }
const realFetch = globalThis.fetch;
async function fetchShim(url, init) {
  url = String(url);
  if (url.startsWith("ext://")) {
    const rel = url.slice(6);
    if (rel === "config.json" && cfg.preset !== undefined) return new Response(JSON.stringify(cfg.preset || {}), { status: 200 });
    const f = path.join(cfg.ext, rel);
    return fs.existsSync(f) ? new Response(fs.readFileSync(f), { status: 200 }) : new Response("", { status: 404 });
  }
  out.fetches.push({ url: url.replace(/\?.*$/, ""), credentials: init && init.credentials,
                     token: !!(init && init.headers && init.headers["X-Foto-Scale-Token"]) });
  return realFetch(url, init);
}
const api = {
  storage: { local: {
    get: async (keys) => { const r = {}; (Array.isArray(keys) ? keys : [keys]).forEach(k => { if (k in store) r[k] = store[k]; }); return r; },
    set: async (o) => { Object.assign(store, o); } } },
  runtime: { getURL: (p) => "ext://" + p, lastError: undefined, onInstalled: ev("installed"), onStartup: ev("startup"),
             onMessage: ev("message"), openOptionsPage: () => { out.optionsOpened = true; } },
  contextMenus: { create: (item, cb) => { out.menus.push(item); if (cb) cb(); }, removeAll: async () => { out.menus = []; },
                  onClicked: ev("clicked") },
  notifications: { create: async (id, o) => { out.notifications.push({ title: o.title, message: o.message, icon: o.iconUrl }); return id; } },
  action: { setBadgeText: async (o) => { out.badges.push(o.text); }, setBadgeBackgroundColor: async () => {}, onClicked: ev("action") },
  alarms: { create: (n, o) => { out.alarm = { name: n, period: o.periodInMinutes }; }, onAlarm: ev("alarm") },
  scripting: { executeScript: async (o) => { out.scripting.push({ tabId: o.target.tabId, arg: o.args[0] });
               return [{ result: cfg.blobData || null }]; } }
};
const sandbox = { console, URL, FormData, Blob, Response, setTimeout: (f, ms) => setTimeout(f, Math.min(ms, 10)), FileReader: undefined,
                  fetch: fetchShim, TextEncoder, decodeURIComponent };
sandbox[cfg.ns] = api;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(cfg.ext, "background.js"), "utf8"), sandbox, { filename: "background.js" });
const FS = sandbox.__fotoScale;
(async () => {
  for (const f of listeners.installed || []) f({ reason: "install" });
  await new Promise(r => setTimeout(r, 400));            // menus and albums settle
  out.menusAfterInstall = out.menus.slice();
  if (cfg.message) {
    out.reply = await new Promise(res => { for (const f of listeners.message || []) f(cfg.message, cfg.sender || {}, res); });
  }
  if (cfg.click) out.result = await FS.onMenuClick(cfg.click, cfg.tab || { id: 7, url: cfg.click.pageUrl });
  if (cfg.action) { for (const f of listeners.action || []) f(); }
  out.storage = { address: store.address || null, token: store.token ? "set" : null, albums: (store.albums || []).map(a => a.name),
                  pending: store.pending ? { address: store.pending.address, token: store.pending.token ? "set" : null } : null };
  out.last = FS.state.last;
  out.alarmListeners = (listeners.alarm || []).length;
  process.stdout.write(JSON.stringify(out) + "\n");
})().catch(e => { process.stdout.write(JSON.stringify({ crash: String(e && e.stack || e) }) + "\n"); });
