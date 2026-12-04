/* Foto Scale extension settings: the Foto Scale address and device token, tested against Foto Scale. */
"use strict";
const B = globalThis.browser || globalThis.chrome;
const $ = (id) => document.getElementById(id);

function say(text, kind) { const s = $("status"); s.textContent = text; s.className = kind || ""; }

function normal(address) {
  let a = String(address || "").trim().replace(/\/+$/, "");
  if (a && !/^https?:\/\//i.test(a)) a = "https://" + a;
  return a;
}

function valid(a) {                                 // a real web address: http(s), a host name, no spaces
  if (/\s/.test(a)) return false;
  try { const u = new URL(a); return /^https?:$/.test(u.protocol) && /^[a-z0-9.-]+$/i.test(u.hostname) && u.hostname.includes("."); }
  catch (e) { return false; }
}

async function load() {
  let s = await B.storage.local.get(["address", "token"]);
  if (!s.address || !s.token) {                    // the download from Foto Scale comes set up
    try { const c = await (await fetch(B.runtime.getURL("config.json"))).json(); if (c.address && c.token) s = c; } catch (e) { /* none */ }
  }
  $("address").value = s.address || "";
  $("token").value = s.token || "";
  if (s.address && s.token) say("Saved. Press Save and test to check the connection.");
}

async function save() {
  const address = normal($("address").value), token = $("token").value.trim();
  if (!valid(address)) { say("Enter the Foto Scale address, like https://howlesh-foto-scale.harrbor.com", "bad"); return; }
  if (!/^fs_[A-Za-z0-9_-]{8,}$/.test(token)) { say("Enter the device token from Foto Scale > Devices (it starts with fs_).", "bad"); return; }
  $("address").value = address;
  $("save").disabled = true; say("Testing…");
  try {
    await B.storage.local.set({ address, token });
    const r = await B.runtime.sendMessage({ type: "refresh" });
    if (r && r.ok) say("Connected. " + r.albums + " album" + (r.albums === 1 ? "" : "s") + " in the menu" + (r.error ? " (Immich: " + r.error + ")" : "") + ".", "good");
    else say((r && r.error) || "No answer from the extension.", "bad");
  } catch (e) { say(e.message, "bad"); }
  finally { $("save").disabled = false; }
}

// 0.2.1: a connect request from Foto Scale's Devices page waits here for your yes (10 minutes at most)
async function showPending() {
  const { pending } = await B.storage.local.get("pending");
  const box = $("pending");
  if (!pending || !pending.address || Date.now() - (pending.at || 0) > 10 * 60 * 1000) { box.hidden = true; return; }
  $("pending-address").textContent = pending.address;
  box.hidden = false;
}

$("pending-yes").addEventListener("click", async () => {
  const { pending } = await B.storage.local.get("pending");
  await B.storage.local.remove("pending");
  $("pending").hidden = true;
  if (!pending) return;
  $("address").value = pending.address;
  $("token").value = pending.token;
  await save();
});
$("pending-no").addEventListener("click", async () => {
  await B.storage.local.remove("pending");
  $("pending").hidden = true;
  say("Not connected.");
});
B.storage.onChanged.addListener((changes) => { if (changes.pending) showPending(); });

$("save").addEventListener("click", save);
$("show").addEventListener("click", () => { const t = $("token"); const show = t.type === "password"; t.type = show ? "text" : "password"; $("show").textContent = show ? "Hide" : "Show"; });
["address", "token"].forEach(id => $(id).addEventListener("keydown", e => { if (e.key === "Enter") save(); }));
load().then(showPending);
