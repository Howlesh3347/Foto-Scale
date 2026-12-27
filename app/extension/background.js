/* Foto Scale for Chrome, Edge and Firefox: right-click a picture to send it to Foto Scale on your server.

   Entries in the picture's menu, each with your Immich albums under it ("Library" first, no album):
     Save to Harrbor                      the picture goes into Immich as it is
     Upscale with Harrbor                 Gigapixel on your PC upscales it; the full-size file is kept
     Upscale and reduce size with Harrbor the same, saved as a much smaller file
   How the picture travels:
     X and Pixiv pictures   the link goes to Foto Scale, which fetches the full-size original itself
     anything else          the extension reads the picture in your browser (it works on sites that need your
                            sign-in) and uploads it; if it cannot, the link goes instead
   It talks only to the Foto Scale address in its settings, with the device token from Foto Scale > Devices. */
"use strict";

const B = globalThis.browser || globalThis.chrome;
const MODES = [["save", "Save to Harrbor"], ["upscale", "Upscale with Harrbor"], ["upscale_reduce", "Upscale and reduce size with Harrbor"]];
const SERVER_FETCHES = [/(^|\.)twimg\.com$/i, /(^|\.)pximg\.net$/i];   // Foto Scale gets the originals of these itself
const MAX_BYTES = 100 * 1024 * 1024;
const MAX_ALBUMS = 40;
const state = { menus: [], last: null };            // what was built and sent last (read by the tests)

function clean(address) { return String(address || "").trim().replace(/\/+$/, ""); }

async function settings() {
  const s = await B.storage.local.get(["address", "token", "albums", "albumsAt"]);
  if (!s.address || !s.token) {                       // the download from Foto Scale comes set up (config.json)
    try {
      const r = await fetch(B.runtime.getURL("config.json"));
      const c = r.ok ? await r.json() : {};
      const now = await B.storage.local.get(["address", "token"]);   // set meanwhile (you, or Connect)? that wins
      if (c && c.address && c.token && !now.address && !now.token) {
        await B.storage.local.set({ address: c.address, token: c.token });
        s.address = c.address; s.token = c.token;
      }
    } catch (e) { /* no preset: set up in the options page */ }
  }
  return s;
}

async function api(path, init) {
  const s = await settings();
  if (!s.address || !s.token) throw new Error("Open the Foto Scale extension's settings and enter the address and token from Foto Scale > Devices.");
  let r;
  try {
    r = await fetch(clean(s.address) + path, Object.assign({}, init, {
      credentials: "omit", headers: Object.assign({}, (init && init.headers) || {}, { "X-Foto-Scale-Token": s.token }) }));
  } catch (e) {
    throw new Error("Foto Scale is not reachable at " + clean(s.address) + ".");
  }
  let j = null;
  try { j = await r.json(); } catch (e) { /* not JSON */ }
  if (r.status === 401) throw new Error("Foto Scale did not accept the token. Copy it again from Foto Scale > Devices.");
  if (!r.ok) throw new Error((j && j.error) || ("Foto Scale answered " + r.status + "."));
  return j || {};
}

async function refreshAlbums() {
  const j = await api("/api/ext/albums");
  const albums = (j.albums || []).filter(a => a && a.id && a.name).map(a => ({ id: String(a.id), name: String(a.name) }));
  await B.storage.local.set({ albums, albumsAt: Date.now() });
  await buildMenus(albums);
  return { albums: albums.length, error: j.error || null };
}

function create(item) {
  state.menus.push(item);
  return new Promise(resolve => {
    try { B.contextMenus.create(item, () => { void (B.runtime.lastError); resolve(); }); } catch (e) { resolve(); }
  });
}

async function buildMenus(albums) {
  if (!albums) albums = (await B.storage.local.get("albums")).albums || [];
  await B.contextMenus.removeAll();
  state.menus = [];
  for (const [mode, title] of MODES) {
    await create({ id: mode, title, contexts: ["image"] });
    await create({ id: mode + "|", parentId: mode, title: "Library (no album)", contexts: ["image"] });
    if (albums.length) {
      await create({ id: mode + "-sep", parentId: mode, type: "separator", contexts: ["image"] });
      for (const a of albums.slice(0, MAX_ALBUMS)) await create({ id: mode + "|" + a.id, parentId: mode, title: a.name, contexts: ["image"] });
    }
  }
}

function fileName(src) {
  try {
    const u = new URL(src);
    if (!/^https?:$/.test(u.protocol)) return "";
    const last = decodeURIComponent(u.pathname.split("/").filter(Boolean).pop() || "");
    return last.replace(/[\\/:*?"<>|\u0000-\u001f]/g, "_").slice(0, 120);
  } catch (e) { return ""; }
}

function serverFetches(src) {
  try { return SERVER_FETCHES.some(re => re.test(new URL(src).hostname)); } catch (e) { return false; }
}

async function readInPage(src, tab) {
  // a blob: picture exists only inside its page: read it there
  if (!tab || tab.id === undefined || !B.scripting) return null;
  const out = await B.scripting.executeScript({
    target: { tabId: tab.id, frameIds: [0] },
    func: async (u) => {
      const b = await (await fetch(u)).blob();
      return await new Promise(res => { const fr = new FileReader(); fr.onload = () => res(fr.result); fr.onerror = () => res(null); fr.readAsDataURL(b); });
    },
    args: [src]
  });
  const data = out && out[0] && out[0].result;
  return data ? await (await fetch(data)).blob() : null;
}

async function grab(src, tab) {
  let blob = null;
  if (/^blob:/i.test(src)) blob = await readInPage(src, tab);
  else {
    const r = await fetch(src, { credentials: "include" });
    if (!r.ok) throw new Error("the site answered " + r.status);
    blob = await r.blob();
  }
  if (!blob || !blob.size) throw new Error("empty picture");
  if (blob.size > MAX_BYTES) throw new Error("larger than 100 MB");
  if (blob.type && !/^image\//i.test(blob.type) && !/octet-stream/i.test(blob.type)) throw new Error("not a picture (" + blob.type + ")");
  return blob;
}

async function capture(mode, album, src, page, tab) {
  const web = /^https?:/i.test(src || "");
  let blob = null, why = "";
  if (!web || !serverFetches(src)) {
    try { blob = await grab(src, tab); } catch (e) { why = e.message; }
  }
  if (!blob && !web) throw new Error("This picture could not be read" + (why ? " (" + why + ")" : "") + ".");
  const fd = new FormData();
  fd.append("mode", mode);
  if (album) fd.append("album", album);
  if (web) fd.append("url", src);
  if (/^https?:/i.test(page || "")) fd.append("page", page);
  const name = fileName(src);
  if (name) fd.append("filename", name);
  if (blob) fd.append("file", blob, name || "picture");
  const j = await api("/api/ext/capture", { method: "POST", body: fd });
  state.last = { mode, album: album || "", how: blob ? "file" : "link", job: j.job, albumName: j.album || null };
  return state.last;
}

async function notify(title, message) {
  try {
    await B.notifications.create("fs-" + Date.now(), { type: "basic", iconUrl: B.runtime.getURL("icons/128.png"), title, message });
  } catch (e) { /* notifications off */ }
}

async function badge(text, color) {
  try {
    await B.action.setBadgeBackgroundColor({ color });
    await B.action.setBadgeText({ text });
    setTimeout(() => { B.action.setBadgeText({ text: "" }).catch(() => {}); }, 4000);
  } catch (e) { /* no badge */ }
}

async function onMenuClick(info, tab) {
  const id = String(info.menuItemId || "");
  const bar = id.indexOf("|");
  if (bar < 0) return null;
  const mode = id.slice(0, bar), album = id.slice(bar + 1);
  if (!MODES.some(m => m[0] === mode)) return null;
  try {
    const r = await capture(mode, album, info.srcUrl || "", info.pageUrl || (tab && tab.url) || "", tab);
    const where = r.albumName ? "album " + r.albumName : "your library";
    await badge("✓", "#2e9e5b");
    await notify(mode === "save" ? "Sent to Immich" : "Sent to be upscaled",
      (mode === "save" ? "Foto Scale is putting it in " : "It will be upscaled and put in ") + where + ".");
    return r;
  } catch (e) {
    await badge("!", "#d93a3a");
    await notify("Foto Scale: not sent", e.message);
    state.last = { error: e.message };
    return state.last;
  }
}

B.contextMenus.onClicked.addListener((info, tab) => { onMenuClick(info, tab); });
B.runtime.onInstalled.addListener(() => {
  buildMenus().then(() => refreshAlbums()).catch(() => {});
  B.alarms.create("albums", { periodInMinutes: 30 });
});
if (B.runtime.onStartup) B.runtime.onStartup.addListener(() => { refreshAlbums().catch(() => buildMenus()); });
B.alarms.onAlarm.addListener(a => { if (a.name === "albums") refreshAlbums().catch(() => {}); });
B.action.onClicked.addListener(() => { B.runtime.openOptionsPage(); });
// 0.2.1: Foto Scale's Devices page asks to connect (through connect.js). Nothing is saved until you confirm in the
// extension's own settings page; the request must come from a page at the address it names.
async function connectRequest(msg, sender) {
  const from = sender && (sender.url || (sender.tab && sender.tab.url)) || "";
  let same = false;
  try { same = !!from && new URL(from).origin === new URL(msg.address).origin; } catch (e) { same = false; }
  if (!same || !/^fs_[A-Za-z0-9_-]{8,}$/.test(String(msg.token || ""))) return false;
  await B.storage.local.set({ pending: { address: new URL(msg.address).origin, token: msg.token, at: Date.now() } });
  await B.runtime.openOptionsPage();
  return true;
}

B.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg && msg.type === "connect") { connectRequest(msg, sender).then(ok => reply({ ok }), () => reply({ ok: false })); return true; }
  if (!msg || msg.type !== "refresh") return false;
  refreshAlbums().then(r => reply(Object.assign({ ok: true }, r)), e => reply({ ok: false, error: e.message }));
  return true;                                        // answers later
});

globalThis.__fotoScale = { connectRequest, settings, refreshAlbums, buildMenus, capture, onMenuClick, fileName, serverFetches, state };
