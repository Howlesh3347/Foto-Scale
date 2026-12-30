/* Foto Scale page */
(function () {
  "use strict";
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var T = function (id) { return $('[data-testid="' + id + '"]'); };
  var S = { settings: null, status: null, albums: [], tokenShown: false, timer: null, thumbFailed: {}, view: "todo", page: 1 };

  // The steps of each choice. Each step says what is true now: still to do (grey), at it or next in line (pulsing), done.
  var STEP = {
    save: { todo: "Save", now: "Saving", done: "Saved", bad: "Not saved" },
    read: { todo: "Read", now: "Reading", done: "Read", bad: "Not read" },
    upscale: { todo: "Upscale", wait: "Waiting to upscale", now: "Upscaling", done: "Upscaled", bad: "Not upscaled" },
    reduce: { todo: "Reduce size", now: "Reducing size", done: "Reduced", bad: "Not reduced" },
    finish: { todo: "Finish", now: "Finishing", done: "Finished", bad: "Not finished" }
  };
  var STEPS = { save: ["save"], upscale: ["save", "upscale", "finish"], upscale_reduce: ["save", "upscale", "reduce", "finish"], reduce: ["read", "reduce", "finish"] };
  var AT = { queued: "save", waiting: "upscale", upscaling: "upscale", upscaled: "finish" };
  var MODE = { save: "Save", upscale: "Upscale", upscale_reduce: "Upscale and reduce size", reduce: "Reduce size" };
  var VIEWS = [["todo", "To do"], ["finished", "Finished"], ["failed", "Failed"]];
  var NOTHING = { todo: "Nothing to do. Send a picture from your browser or phone, tag one in Immich, or use Add.", finished: "Nothing finished yet.", failed: "Nothing failed." };

  function api(method, path, body) {
    var opt = { method: method, headers: {} };
    if (body instanceof FormData) opt.body = body;
    else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
    return fetch(path, opt).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) throw new Error(j.error || ("HTTP " + r.status));
        return j;
      });
    });
  }
  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") e.textContent = attrs[k];
      else if (k === "class") e.className = attrs[k];
      else if (k.slice(0, 2) === "on") e.addEventListener(k.slice(2), attrs[k]);
      else e.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }
  function msg(node, text, kind) { node.textContent = text || ""; node.className = node.className.replace(/\s*is-(good|bad)/g, "") + (kind ? " is-" + kind : ""); }
  function when(t) { if (!t) return ""; var d = new Date(t * 1000); return d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }); }

  // -- tabs
  function showTab(name) {
    $$(".fs-tab").forEach(function (b) { b.classList.toggle("is-on", b.dataset.tab === name); });
    $$(".fs-pane").forEach(function (p) { p.classList.toggle("is-on", p.dataset.pane === name); });
    try { history.replaceState(null, "", "#" + name); } catch (e) {}
  }
  $$(".fs-tab").forEach(function (b) { b.addEventListener("click", function () { showTab(b.dataset.tab); }); });
  window.addEventListener("hashchange", function () { var h = location.hash.slice(1); if ($('[data-tab="' + h + '"]')) showTab(h); });

  // -- queue
  function jobCard(j) {
    var names = STEPS[j.mode] || STEPS.save, failed = j.state === "failed";
    // a failed job stopped at its first step (never read), at Gigapixel, or while finishing
    var at = failed ? (!j.width ? 0 : j.reduced_mb ? names.indexOf("finish") : 1) : j.state === "finished" ? names.length
      : j.state === "upscaled" && !j.reduced_mb && names.indexOf("reduce") > 0 ? names.indexOf("reduce") : Math.max(0, names.indexOf(AT[j.state]));
    var steps = names.map(function (n, i) {
      var is = i < at ? "done" : i > at ? "todo" : failed ? "bad" : "now";
      var small = n === "reduce" && is === "done" ? (j.reduced_mb ? "Reduced " + (j.reduced_from_mb ? "from " + j.reduced_from_mb.toFixed(1) + " MB " : "") + "to " + j.reduced_mb.toFixed(1) + " MB" : /^Already small/.test(j.note || "") ? "Already small" : "") : "";
      return el("span", { class: "fs-step is-" + (is === "now" && j.queued_there ? "next" : is), "data-step": n, text: small ? small : is === "now" && j.queued_there ? "In Gigapixel's queue" : is === "now" && j.state === "waiting" ? STEP[n].wait : STEP[n][is] });
    });
    var note = j.state === "failed" ? (j.error || "Failed") : (j.error ? "Retrying: " + j.error : (j.note || ""));
    var actions = el("div", { class: "fs-job-actions" }, [
      j.state === "failed" ? el("button", { class: "fs-btn fs-btn-sm", text: "Retry", "data-action": "retry", onclick: function (ev) { ev.stopPropagation(); retry(j.id); } }) : null,
      el("button", { class: "fs-btn fs-btn-sm", text: "Remove", "data-action": "remove", onclick: function (ev) { ev.stopPropagation(); removeJob(j.id); } })
    ]);
    // 0.2.6: a small preview so the picture is easy to recognise (kept from when it came in, or Immich's own)
    var thumb = el("div", { class: "fs-thumb", "data-testid": "job-thumb" });
    if (j.thumb && !(S.thumbFailed[j.id] > Date.now() - 60000)) {
      var img = thumbImg(j.id);
      thumb.appendChild(img);
    }
    return el("div", { class: "fs-job" + (j.state === "failed" ? " is-failed" : ""), "data-job": j.id, "data-state": j.state, onclick: function () { details(j.id); } }, [
      thumb,
      el("div", { class: "fs-job-body" }, [
      el("div", { class: "fs-job-top" }, [
        el("span", { class: "fs-job-name", text: j.filename || j.source_url || ("Picture " + j.id) }),
        el("span", { class: "fs-pill" + (j.mode === "save" ? "" : " fs-pill-process"), text: MODE[j.mode] || j.mode }),
        el("span", { class: "fs-pill", text: j.album_name || "Library" }),
        actions
      ]),
      el("div", { class: "fs-steps" }, steps),
      note ? el("div", { class: "fs-job-note" + (j.state === "failed" ? " is-bad" : ""), text: note }) : null
      ])
    ]);
  }
  // the queue is drawn again every few seconds: keep each preview's <img> so it is not loaded (and flicker) again
  var THUMBS = {};
  function thumbImg(id) {
    var img = THUMBS[id];
    if (!img) {
      img = THUMBS[id] = el("img", { alt: "", loading: "lazy", decoding: "async", src: "/api/jobs/" + id + "/thumb" });
      img.addEventListener("error", function () { img.remove(); delete THUMBS[id]; S.thumbFailed[id] = Date.now(); });
    }
    return img;
  }
  function paintStatus(st) {
    S.status = st;
    T("version").textContent = "v" + st.version;
    var c = st.counts, working = (c.queued || 0) + (c.upscaled || 0);
    var vals = { todo: (c.waiting || 0) + (c.upscaling || 0) + working, finished: c.finished || 0, failed: c.failed || 0 };
    paintViews(vals);
    var parts = [[c.waiting, "waiting for Gigapixel"], [c.upscaling, "in Gigapixel"], [working, "being saved or reduced"]].filter(function (p) { return p[0]; });
    T("counts").textContent = parts.map(function (p) { return p[0] + " " + p[1]; }).join(", ");
    T("counts").hidden = st.view !== "todo" || !parts.length;
    S.page = st.page;
    paintPages(st.page, st.pages);
    // Drawn again only when something changed. All pulse together, also the ones drawn later.
    var list = T("jobs"), again = Object.keys(S.thumbFailed).filter(function (id) { return S.thumbFailed[id] < Date.now() - 60000; });
    var now = JSON.stringify([st.jobs, again]);          // a preview that failed is tried again after a minute
    if (now !== S.drawn) {
      S.drawn = now;
      list.textContent = "";
      list.style.setProperty("--fs-beat", -(Date.now() % 1800) + "ms");
      st.jobs.forEach(function (j) { list.appendChild(jobCard(j)); });
    }
    list.classList.toggle("is-paused", !!st.paused);
    T("empty").hidden = st.jobs.length > 0; T("empty").textContent = NOTHING[st.view] || "";
    T("pause").textContent = st.paused ? "Resume" : "Pause";
    var b = T("banner"), problems = [];
    if (!st.immich_ready) problems.push("Add your Immich API key in Settings to start.");
    var seen = (st.pc && st.pc.seen) || 0, here = seen * 1000 > Date.now() - 120000;
    if (!here && c.waiting) problems.push(c.waiting + (c.waiting === 1 ? " picture waits" : " pictures wait") + " for Gigapixel. Open Harrbor on your PC to go on.");
    if (st.pc && st.pc.problem) problems.push("Gigapixel: " + st.pc.problem);
    if (st.paused) problems.push("Paused: new pictures wait until you press Resume.");
    b.hidden = !problems.length; b.textContent = problems.join(" ");
    var ps = T("pc-status");
    ps.textContent = here ? "Harrbor on your PC is ready." : seen ? "Harrbor on your PC was last here " + when(seen) + "." : "Harrbor on your PC has not been here yet.";
    ps.className = "fs-status" + (here ? " is-good" : "");
  }
  // The three lists, and the pages of the one that shows. Drawn again only when they change, so a press is never lost.
  function paintViews(vals) {
    var box = T("views"), now = JSON.stringify([vals, S.view]);
    if (now === box.drawn) return;
    box.drawn = now; box.textContent = "";
    VIEWS.forEach(function (v) {
      box.appendChild(el("button", { class: "fs-view" + (v[0] === S.view ? " is-on" : "") + (v[0] === "failed" && vals.failed ? " is-bad" : ""), role: "tab",
        "aria-selected": String(v[0] === S.view), "data-view": v[0], onclick: function () { go(v[0], 1); } }, [v[1], el("b", { text: String(vals[v[0]]) })]));
    });
  }
  function paintPages(page, pages) {
    ["pages-top", "pages-bottom"].forEach(function (id) {
      var nav = T(id), now = page + "/" + pages;
      nav.hidden = pages < 2;
      if (now === nav.drawn) return;
      nav.drawn = now; nav.textContent = "";
      var to = function (n, text, label) {
        var b = el("button", { class: "fs-btn fs-btn-sm" + (n === page && !label ? " is-on" : ""), text: text, onclick: function () { go(S.view, n, id === "pages-bottom"); } });
        if (label) b.setAttribute("aria-label", label); else b.setAttribute("data-page", n);
        if (n === page && !label) b.setAttribute("aria-current", "page");
        if (n < 1 || n > pages) b.disabled = true;
        nav.appendChild(b);
      };
      to(page - 1, "\u2039", "Previous page");
      var last = 0;
      for (var n = 1; n <= pages; n++) {
        if (n > 1 && n < pages && Math.abs(n - page) > 2) continue;
        if (n - last > 1) nav.appendChild(el("span", { class: "fs-gap", text: "\u2026" }));
        to(n, String(n)); last = n;
      }
      to(page + 1, "\u203a", "Next page");
    });
  }
  function go(view, page, up) {
    S.view = view; S.page = page;
    return refresh().then(function () { if (up) window.scrollTo(0, 0); });
  }
  function refresh() {
    var asked = S.view + S.page;
    return api("GET", "/api/status?view=" + S.view + "&page=" + S.page).then(function (st) { if (asked === S.view + S.page) paintStatus(st); }).catch(function (e) { var b = T("banner"); b.hidden = false; b.textContent = "Foto Scale is not answering: " + e.message; });
  }
  function retry(id) { api("POST", "/api/jobs/" + id + "/retry").then(refresh).catch(function (e) { dialog("Could not retry", e.message); }); }
  function removeJob(id) { api("DELETE", "/api/jobs/" + id).then(refresh).catch(function (e) { dialog("Could not remove", e.message); }); }
  function details(id) {
    api("GET", "/api/jobs/" + id).then(function (j) {
      var body = el("div", {}, j.events.map(function (e) { return el("div", { class: "fs-ev" }, [el("time", { text: when(e.at) }), el("span", { text: e.text })]); }));
      dialog(j.filename || ("Picture " + j.id), body);
    });
  }
  function dialog(title, body) {
    var d = T("dialog");
    $(".fs-dialog-title", d).textContent = title;
    var b = $(".fs-dialog-body", d); b.textContent = "";
    if (typeof body === "string") b.textContent = body; else b.appendChild(body);
    d.hidden = false;
  }
  T("dialog").addEventListener("click", function (e) { if (e.target === T("dialog") || e.target.hasAttribute("data-close")) T("dialog").hidden = true; });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") T("dialog").hidden = true; });
  T("pause").addEventListener("click", function () {
    api("PUT", "/api/settings", { paused: !(S.status && S.status.paused) }).then(refresh);
  });

  // -- add
  function loadAlbums(force) {
    return api("GET", "/api/albums" + (force ? "?refresh=1" : "")).then(function (r) {
      S.albums = r.albums || [];
      var sel = T("album"), keep = sel.value; sel.textContent = "";
      sel.appendChild(el("option", { value: "", text: "Library (no album)" }));
      S.albums.forEach(function (a) { sel.appendChild(el("option", { value: a.id, text: a.name })); });
      sel.value = keep;
      var names = S.albums.map(function (a) { return a.name; }), ids = S.albums.map(function (a) { return a.id; });
      fillSelect(T("tag-album"), ids, names);
      fillSelect(T("share-album"), ["last", ""].concat(ids), ["The one used last on the phone", "Library (no album)"].concat(names));
      paintShare();
    }).catch(function () {});
  }
  var drop = T("drop");
  ["dragenter", "dragover"].forEach(function (n) { drop.addEventListener(n, function () { drop.classList.add("is-over"); }); });
  ["dragleave", "drop"].forEach(function (n) { drop.addEventListener(n, function () { drop.classList.remove("is-over"); }); });
  T("file").addEventListener("change", function () {
    var n = T("file").files.length;
    $("span", drop).textContent = n ? n + " picture" + (n > 1 ? "s" : "") + " chosen" : "Drop pictures here or click to choose";
  });
  T("add-go").addEventListener("click", function () {
    var files = Array.prototype.slice.call(T("file").files), link = T("link").value.trim(), out = T("add-msg");
    if (!files.length && !link) { msg(out, "Choose a picture or paste a link.", "bad"); return; }
    var jobs = files.map(function (f) { var fd = new FormData(); fd.append("file", f); fd.append("filename", f.name); return fd; });
    if (link) { var fd = new FormData(); fd.append("url", link); jobs.push(fd); }
    jobs.forEach(function (fd) { fd.append("mode", T("mode").value); fd.append("album", T("album").value); });
    T("add-go").disabled = true; msg(out, "Adding…");
    Promise.all(jobs.map(function (fd) { return api("POST", "/api/upload", fd); })).then(function (r) {
      msg(out, "Added " + r.length + " picture" + (r.length > 1 ? "s" : "") + ".", "good");
      T("file").value = ""; T("link").value = ""; $("span", drop).textContent = "Drop pictures here or click to choose";
      refresh();
    }).catch(function (e) { msg(out, e.message, "bad"); }).then(function () { T("add-go").disabled = false; });
  });

  // -- settings
  function fillSelect(sel, values, labels) {
    sel.textContent = "";
    values.forEach(function (v, i) { sel.appendChild(el("option", { value: v, text: labels ? labels[i] : v })); });
  }
  function paintSettings(r) {
    S.settings = r.settings;
    if (r.models) fillSelect(T("model"), r.models);
    if (r.factors) fillSelect(T("factor"), r.factors, r.factors.map(function (f) { return f + "x"; }));
    $$("[data-key]").forEach(function (inp) {
      var v = S.settings[inp.dataset.key];
      if (inp.type === "checkbox") inp.checked = !!v; else inp.value = v === undefined || v === null ? "" : v;
      paintVal(inp);
    });
    paintShare();
    T("address").value = location.origin;
    // 0.2.0: the extension downloads come set up with the address this page is open at
    T("ext-chrome").href = "/api/extension/chrome?address=" + encodeURIComponent(location.origin);
    T("ext-firefox").href = "/api/extension/firefox?address=" + encodeURIComponent(location.origin);
    // 0.2.3: in desktop Firefox, the button starts Firefox's own add-on install (no file to open)
    if (/Firefox\//.test(navigator.userAgent) && !/Android|Mobile/.test(navigator.userAgent)) {
      T("ext-firefox").removeAttribute("download");
      T("ext-firefox").href += "&install=1";
    }
  }
  // The albums and the settings arrive in any order; an album that is gone counts as none.
  function paintShare() {
    if (!S.settings) return;
    var a = T("share-album"); a.value = S.settings.share_album;
    if (a.selectedIndex < 0 && !S.albums.length && S.settings.share_album) {      // Immich did not answer: keep the choice
      a.appendChild(el("option", { value: S.settings.share_album, text: "The album chosen before" })); a.value = S.settings.share_album;
    }
    if (a.selectedIndex < 0) a.value = "";
    T("share-direct").hidden = T("share-ask").checked;
  }
  T("share-ask").addEventListener("change", function () { T("share-direct").hidden = T("share-ask").checked; });

  // -- tags in Immich that name an album
  function paintTags(r) {
    var list = T("album-tags"); list.textContent = "";
    r.tags.forEach(function (t) {
      list.appendChild(el("div", { class: "fs-item", "data-tag": t.tag }, [
        el("span", { class: "fs-item-name", text: MODE[t.mode] + " \u2192 " + t.album }),
        el("button", { class: "fs-btn fs-btn-sm", text: "Remove", "aria-label": "Remove the tag for " + t.album, onclick: function () { tagsCall("DELETE", "/api/album-tags/" + t.id); } })
      ]));
    });
  }
  function tagsCall(method, path, body) {
    return api(method, path, body).then(function (r) { paintTags(r); msg(T("tag-msg"), ""); })
      .catch(function (e) { msg(T("tag-msg"), e.message, "bad"); });
  }
  T("tag-add").addEventListener("click", function () { tagsCall("POST", "/api/album-tags", { mode: T("tag-mode").value, album: T("tag-album").value }); });
  function paintVal(inp) {
    if (inp.type !== "range") return;
    var out = inp.parentNode.querySelector(".fs-val");
    if (out) out.textContent = inp.value;
  }
  $$("input[type=range]").forEach(function (r) { r.addEventListener("input", function () { paintVal(r); }); });
  function loadSettings() { return api("GET", "/api/settings").then(paintSettings); }
  function collect() {
    var out = {};
    $$("[data-key]").forEach(function (inp) {
      var k = inp.dataset.key, v = inp.type === "checkbox" ? inp.checked : inp.value;
      if (inp.type === "range" || "number" in inp.dataset) v = Number(v);
      out[k] = v;
    });
    return out;
  }
  function save(extra) {
    var body = collect();
    Object.keys(extra || {}).forEach(function (k) { body[k] = extra[k]; });
    return api("PUT", "/api/settings", body).then(function (r) { paintSettings(r); msg(T("save-msg"), "Saved.", "good"); return r; })
      .catch(function (e) { msg(T("save-msg"), e.message, "bad"); throw e; });
  }
  T("save").addEventListener("click", function () { save().catch(function () {}); });
  T("immich-test").addEventListener("click", function () {
    var out = T("immich-msg"); msg(out, "Saving and testing…");
    save().then(function () { return api("POST", "/api/immich/test"); }).then(function (r) {
      if (r.ok) { msg(out, "Connected. " + r.albums + " album" + (r.albums === 1 ? "" : "s") + " found.", "good"); loadAlbums(true); refresh(); }
      else msg(out, r.error, "bad");
    }).catch(function (e) { msg(out, e.message, "bad"); });
  });
  // -- devices
  T("token-show").addEventListener("click", function () {
    if (S.tokenShown) { T("token").type = "password"; S.tokenShown = false; T("token-show").textContent = "Show"; return; }
    api("GET", "/api/settings/token").then(function (r) { T("token").value = r.token; T("token").type = "text"; S.tokenShown = true; T("token-show").textContent = "Hide"; });
  });
  T("token-copy").addEventListener("click", function () {
    api("GET", "/api/settings/token").then(function (r) { return navigator.clipboard.writeText(r.token); })
      .then(function () { T("token-copy").textContent = "Copied"; setTimeout(function () { T("token-copy").textContent = "Copy"; }, 1500); })
      .catch(function () { dialog("Copy", "Your browser did not allow copying. Press Show and copy it by hand."); });
  });
  T("token-new").addEventListener("click", function () {
    api("POST", "/api/settings/token").then(function (r) { T("token").value = r.token; T("token").type = "text"; S.tokenShown = true; T("token-show").textContent = "Hide";
      dialog("New token", "The old token stops working now. Connect your browser extension again (Devices)."); });
  });
  T("token").type = "password"; T("token").value = "••••••••••••••••";

  // 0.2.1: hand the extension in this browser the address and token (it asks you to confirm in its own page)
  T("ext-connect").addEventListener("click", function () {
    var out = T("ext-msg");
    if (!document.documentElement.getAttribute("data-foto-scale-extension")) {
      msg(out, "The extension is not in this browser yet. Install it, then reload this page.", "bad"); return;
    }
    api("GET", "/api/settings/token").then(function (r) {
      window.postMessage({ type: "foto-scale-connect", address: location.origin, token: r.token }, location.origin);
      msg(out, "The extension opened its settings: press Connect there.", "good");
    }).catch(function (e) { msg(out, e.message, "bad"); });
  });
  // 0.2.2: say so when the extension in this browser is already connected to this Foto Scale
  function extState() {
    var h = document.documentElement, out = T("ext-msg");
    if (h.getAttribute("data-foto-scale-connected") === "yes") msg(out, "This browser's extension is connected. Right-click a picture to send it.", "good");
  }
  new MutationObserver(extState).observe(document.documentElement, { attributes: true, attributeFilter: ["data-foto-scale-connected"] });
  extState();
  api("GET", "/api/extension").then(function (r) {
    T("how-firefox-signed").hidden = !r.firefox_signed;
    T("how-firefox-temp").hidden = !!r.firefox_signed;
    T("how-firefox-note").hidden = !!r.firefox_signed;
    T("ext-firefox").textContent = r.firefox_signed ? "Firefox (.xpi, signed)" : "Firefox (.xpi)";
  }).catch(function () {});

  // -- start
  var start = (location.hash || "#queue").slice(1);
  if ($('[data-tab="' + start + '"]')) showTab(start);
  var loadChoices = api("GET", "/api/choices").then(function (r) { fillSelect(T("mode"), r.choices.map(function (c) { return c.id; }), r.choices.map(function (c) { return c.title; })); T("mode").value = "upscale_reduce";
    fillSelect(T("share-mode"), r.share.map(function (c) { return c.id; }), r.share.map(function (c) { return c.title; }));
    var orders = r.choices.filter(function (c) { return c.id !== "save"; });
    fillSelect(T("tag-mode"), orders.map(function (c) { return c.id; }), orders.map(function (c) { return c.title; })); T("tag-mode").value = "upscale_reduce"; });
  Promise.all([loadChoices.then(loadSettings), refresh().then(function () { if (S.status && S.status.immich_ready) tagsCall("GET", "/api/album-tags"); }), loadAlbums()]).then(function () { document.body.setAttribute("data-ready", "1"); });
  S.timer = setInterval(function () { if (!document.hidden) refresh(); }, 4000);
  window.FotoScale = { refresh: refresh, state: S };
})();
