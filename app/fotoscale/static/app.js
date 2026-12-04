/* Foto Scale page */
(function () {
  "use strict";
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var T = function (id) { return $('[data-testid="' + id + '"]'); };
  var S = { settings: null, status: null, albums: [], tokenShown: false, timer: null, thumbFailed: {} };

  var STEP_NAMES = ["Downloaded", "Downscaled", "Upscaled", "Finished"];
  var STEP_OF = { queued: -1, downloaded: 0, downscaled: 1, upscaling: 1, upscaled: 2, finished: 3 };
  var COUNTS = [["queued", "Waiting"], ["working", "In progress"], ["upscaling", "In Topaz"], ["finished", "Finished"], ["failed", "Failed"]];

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
    var now = STEP_OF[j.state];
    // where a failed job stopped: before Immich (0), shrinking (1), in Topaz (2), saving the finished file (3)
    var failedAt = j.state !== "failed" ? -2 : !j.orig_asset ? 0 : j.skip_topaz ? 3 : j.factor ? 2 : 1;
    var steps = STEP_NAMES.map(function (n, i) {
      var cls = "fs-step";
      if (j.state === "failed") cls += i < failedAt ? " is-done" : (i === failedAt ? " is-bad" : "");
      else if (j.mode === "send" && j.state === "finished") cls += (i === 0 || i === 3) ? " is-done" : "";
      else if (i <= now) cls += " is-done";
      else if (i === now + 1) cls += " is-now";
      if (j.mode === "send" && (i === 1 || i === 2)) return null;
      if (j.skip_topaz && (i === 1 || i === 2)) return null;
      return el("span", { class: cls, text: n });
    });
    var note = j.state === "failed" ? (j.error || "Failed") : (j.error ? "Retrying: " + j.error : (j.note || ""));
    var actions = el("div", { class: "fs-job-actions" }, [
      j.state === "failed" ? el("button", { class: "fs-btn fs-btn-sm", text: "Retry", "data-action": "retry", onclick: function (ev) { ev.stopPropagation(); retry(j.id); } }) : null,
      j.state !== "upscaling" ? el("button", { class: "fs-btn fs-btn-sm", text: "Remove", "data-action": "remove", onclick: function (ev) { ev.stopPropagation(); removeJob(j.id); } }) : null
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
        el("span", { class: "fs-pill" + (j.mode === "process" ? " fs-pill-process" : ""), text: j.mode === "process" ? "Process" : "Send" }),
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
    var c = st.counts, working = (c.downloaded || 0) + (c.downscaled || 0) + (c.upscaled || 0);
    var vals = { queued: c.queued || 0, working: working, upscaling: c.upscaling || 0, finished: c.finished || 0, failed: c.failed || 0 };
    var counts = T("counts"); counts.textContent = "";
    COUNTS.forEach(function (k) { counts.appendChild(el("div", { class: "fs-count", "data-count": k[0] }, [el("b", { text: String(vals[k[0]]) }), el("span", { text: k[1] })])); });
    var list = T("jobs"); list.textContent = "";
    st.jobs.forEach(function (j) { list.appendChild(jobCard(j)); });
    T("empty").hidden = st.jobs.length > 0;
    T("pause").textContent = st.paused ? "Resume" : "Pause";
    var b = T("banner"), problems = [];
    if (!st.immich_ready) problems.push("Add your Immich API key in Settings to start.");
    if (st.topaz && st.topaz.signed_in === false) problems.push("Topaz is not signed in. Open the Topaz tab and sign in once.");
    if (st.paused) problems.push("Paused: new pictures wait until you press Resume.");
    b.hidden = !problems.length; b.textContent = problems.join(" ");
    var ts = T("topaz-status"), tz = st.topaz || {};
    if (tz.reading) { ts.textContent = "Reading models from Topaz… (a minute or two: it opens each one, More included)"; ts.className = "fs-status"; }
    else if (tz.signed_in === true) { ts.textContent = "Signed in to Topaz."; ts.className = "fs-status is-good"; }
    else if (tz.signed_in === false) { ts.textContent = "Not signed in: " + (tz.error || ""); ts.className = "fs-status is-bad"; }
    else if (tz.error) { ts.textContent = tz.error; ts.className = "fs-status is-bad"; }
  }
  function refresh() {
    return api("GET", "/api/status").then(paintStatus).catch(function (e) { var b = T("banner"); b.hidden = false; b.textContent = "Foto Scale is not answering: " + e.message; });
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
  var DS_LABEL = { "lanczos3": "Lanczos3", "catmull-rom": "Catmull-Rom", "magic-kernel-sharp": "Magic Kernel Sharp", "area": "Area" };
  function paintSettings(r) {
    S.settings = r.settings;
    if (r.downscalers) fillSelect(T("downscaler"), r.downscalers, r.downscalers.map(function (d) { return DS_LABEL[d] || d; }));
    $$("[data-key]").forEach(function (inp) {
      var v = S.settings[inp.dataset.key];
      if (inp.type === "checkbox") inp.checked = !!v; else inp.value = v === undefined || v === null ? "" : v;
      paintVal(inp);
    });
    var fam = T("family"), models = S.settings.topaz_models || {};
    fillSelect(fam, Object.keys(models));
    fam.value = S.settings.topaz_family;
    paintModels();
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
  function paintModels() {
    var models = (S.settings.topaz_models || {})[T("family").value] || [];
    fillSelect(T("model"), models);
    T("model").value = models.indexOf(S.settings.topaz_model) >= 0 ? S.settings.topaz_model : (models[0] || "");
  }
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
      if (inp.type === "range" || inp.type === "number") v = Number(v);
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
  T("inflight").addEventListener("change", function () { save().catch(function () {}); });
  T("family").addEventListener("change", function () { paintModels(); save({ topaz_family: T("family").value, topaz_model: T("model").value }).catch(function () {}); });
  T("model").addEventListener("change", function () { save({ topaz_family: T("family").value, topaz_model: T("model").value }).catch(function () {}); });
  T("immich-test").addEventListener("click", function () {
    var out = T("immich-msg"); msg(out, "Saving and testing…");
    save().then(function () { return api("POST", "/api/immich/test"); }).then(function (r) {
      if (r.ok) { msg(out, "Connected. " + r.albums + " album" + (r.albums === 1 ? "" : "s") + " found.", "good"); loadAlbums(true); refresh(); }
      else msg(out, r.error, "bad");
    }).catch(function (e) { msg(out, e.message, "bad"); });
  });
  T("topaz-check").addEventListener("click", function () {
    T("topaz-status").textContent = "Checking…"; T("topaz-status").className = "fs-status";
    api("POST", "/api/topaz/signin_check").then(function () { setTimeout(refresh, 4000); });
  });
  T("topaz-view").addEventListener("click", function () { api("POST", "/api/topaz/open_signin").catch(function () {}); });
  T("refresh-models").addEventListener("click", function () {
    // 0.2.3: watch until the reading is done (it opens every model, More included), then show the new list
    var started = Date.now(), seenReading = false, btn = T("refresh-models");
    btn.disabled = true;
    api("POST", "/api/topaz/refresh_models").then(function () {
      (function poll() {
        api("GET", "/api/status").then(function (st) {
          paintStatus(st);
          var tz = st.topaz || {};
          if (tz.reading) seenReading = true;
          var done = (seenReading && !tz.reading) || (tz.models_read && tz.models_read * 1000 > started) || Date.now() - started > 300000;
          if (done) { btn.disabled = false; loadSettings(); } else setTimeout(poll, 2000);
        }).catch(function () { btn.disabled = false; });
      })();
    }).catch(function () { btn.disabled = false; });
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
      dialog("New token", "The old token stops working now. Connect your browser extension and Harrbor again (Devices)."); });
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

  // 0.2.4: Share to Harrbor. Inside the Harrbor app for Android (2.18.24 or newer), Connect Harrbor hands it this
  // address and the token through a harrbor: link; Harrbor checks the address is on its own dashboard and asks you.
  var HARRBOR_SHARE = [2, 18, 24];
  function harrborPhone(ua) {
    var m = /Harrbor\/(\d+)\.(\d+)\.(\d+)/.exec(ua || "");
    if (!m || !/Android/.test(ua)) return null;
    var v = [+m[1], +m[2], +m[3]], ok = true;
    for (var i = 0; i < 3; i++) { if (v[i] !== HARRBOR_SHARE[i]) { ok = v[i] > HARRBOR_SHARE[i]; break; } }
    return { version: v.join("."), share: ok };
  }
  function goHarrbor(url) {
    try { window.top.location.href = url; } catch (e) { location.href = url; }
  }
  window.FotoScaleHarrbor = { phone: harrborPhone, go: goHarrbor };      // go: replaced by the tests
  (function () {
    var h = harrborPhone(navigator.userAgent), out = T("harrbor-msg");
    if (!h) {
      out.textContent = "Open Foto Scale in the Harrbor app on your Android phone (install it from your dashboard: Studio > Apps), come to Devices and press Connect Harrbor.";
    } else if (!h.share) {
      out.textContent = "This Harrbor (" + h.version + ") is too old for sharing: update it (the dashboard offers the update), then come back here.";
    } else {
      T("harrbor-actions").hidden = false;
      out.textContent = "Harrbor asks you to confirm, then says when it is connected.";
    }
    T("harrbor-connect").addEventListener("click", function () {
      api("GET", "/api/settings/token").then(function (r) {
        window.FotoScaleHarrbor.go("harrbor:fotoscale?address=" + encodeURIComponent(location.origin) + "&token=" + encodeURIComponent(r.token));
      }).catch(function (e) { out.textContent = e.message; });
    });
    T("harrbor-disconnect").addEventListener("click", function () { window.FotoScaleHarrbor.go("harrbor:fotoscale?address="); });
  })();

  // -- start
  var start = (location.hash || "#queue").slice(1);
  if ($('[data-tab="' + start + '"]')) showTab(start);
  Promise.all([loadSettings(), refresh(), loadAlbums()]).then(function () { document.body.setAttribute("data-ready", "1"); });
  S.timer = setInterval(function () { if (!document.hidden) refresh(); }, 4000);
  window.FotoScale = { refresh: refresh, state: S };
})();
