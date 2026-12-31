/* Settings of the extension: one code from Harrbor with the address and the token, tested against your server. */
"use strict";
const B = globalThis.browser || globalThis.chrome;
const $ = (id) => document.getElementById(id);

function say(text, kind) { const s = $("status"); s.textContent = text; s.className = kind || ""; }

function read(code) {                               // "https://api.example.com#hp_…"
  const m = /^(https?:\/\/[a-z0-9.:-]+)\/?#((?:hp|fs)_[A-Za-z0-9_-]{8,})$/i.exec(String(code || "").trim());
  return m && { address: m[1], token: m[2] };
}

async function load() {
  let s = await B.storage.local.get(["address", "token"]);
  if (!s.address || !s.token) {                    // the download from Harrbor comes set up
    try { const c = await (await fetch(B.runtime.getURL("config.json"))).json(); if (c.address && c.token) s = c; } catch (e) { /* none */ }
  }
  if (!s.address || !s.token) return;
  $("code").value = s.address + "#" + s.token;
  say("Saved. Press Save and test to check the connection.");
}

async function save() {
  const c = read($("code").value);
  if (!c) { say("This is not a connection code. Copy it in Harrbor: Photos > Automation > settings.", "bad"); return; }
  $("save").disabled = true; say("Testing…");
  try {
    await B.storage.local.set(c);
    const r = await B.runtime.sendMessage({ type: "refresh" });
    if (r && r.ok) say("Connected. " + r.albums + " album" + (r.albums === 1 ? "" : "s") + " in the menu" + (r.error ? " (" + r.error + ")" : "") + ".", "good");
    else say((r && r.error) || "No answer from the extension.", "bad");
  } catch (e) { say(e.message, "bad"); }
  finally { $("save").disabled = false; }
}

$("save").addEventListener("click", save);
$("show").addEventListener("click", () => { const t = $("code"); const show = t.type === "password"; t.type = show ? "text" : "password"; $("show").textContent = show ? "Hide" : "Show"; });
$("code").addEventListener("keydown", e => { if (e.key === "Enter") save(); });
load();
