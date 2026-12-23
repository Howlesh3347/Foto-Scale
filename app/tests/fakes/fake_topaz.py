"""A stand-in for the Topaz web app, laid out like the real page (Talha's screenshots, Dec 2026):
sidebar (New, My files, ...), model tabs (Wonder, Bloom 2, ..., More +), Upload / Select asset, a scale chip that shows
only a number and a model chip after it, "1 image attached", "ctrl + enter" and a send button, then a run page with
"25% Upscaling", "0 of 1 enhanced" -> "1 of 1 enhanced", Download and Download all.
It also records every click and how many mouse moves led up to it, so tests can check Foto Scale acts like a person."""

import io
import json
import threading
import time
import uuid

from PIL import Image
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

# None: no version chip for that model (like Bloom 2 on the real page)
FAMILIES = {"Wonder": ["Wonder 4", "Wonder 3.5", "Wonder 3"], "Bloom 2": None,
            "Standard Upscaler": ["Standard V2", "High Fidelity V2"], "Denoise Max": None, "Photo Restoration": None}
MORE = {"Creative Upscaler": None, "Autopilot": None, "Super Focus v3": ["Super Focus v3", "Super Focus v2"], "Unblur": None}

STYLE = """
body{margin:0;background:#141414;color:#eee;font:15px system-ui,sans-serif;display:flex;min-height:100vh}
aside{width:260px;background:#1b1b1b;padding:18px;display:flex;flex-direction:column;gap:6px}
aside a{color:#ddd;text-decoration:none;padding:10px 12px;border-radius:10px;display:block}
main{flex:1;padding:30px;display:flex;flex-direction:column;align-items:center}
.tabs{display:flex;gap:10px;margin:30px 0 14px} .tabs button{padding:8px 16px;border-radius:20px;background:#222;color:#ddd;border:1px solid #333}
.tabs button.on{background:#b4553f}
.box{width:900px;min-height:420px;background:#1e1e1e;border-radius:18px;padding:20px;position:relative}
.chips{position:absolute;left:20px;bottom:20px;display:flex;gap:10px}
.chips button{padding:8px 14px;border-radius:14px;background:#2a2a2a;color:#ddd;border:0}
.send{position:absolute;right:20px;bottom:20px;width:44px;height:44px;border-radius:22px;border:0;background:#b4553f}
.hint{position:absolute;right:76px;bottom:32px;color:#999;font-size:13px}
.pop{position:absolute;background:#262626;border:1px solid #333;border-radius:14px;padding:14px;z-index:5}
.pop button{display:inline-block;margin:4px;padding:8px 14px;background:#333;color:#ddd;border:0;border-radius:8px}
.big{font-size:40px;font-weight:700}
"""

PAGE_JS = """
window.__moves = 0;
document.addEventListener('mousemove', function(){ window.__moves++; }, true);
document.addEventListener('click', function(e){
  var t = e.target.closest('button,a,label') || e.target, r = t.getBoundingClientRect();
  var inside = e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
  var body = JSON.stringify({tag: t.tagName, text:(t.innerText||'').trim().slice(0,40), moves: window.__moves, inside: inside, at: Date.now(), trusted: e.isTrusted});
  navigator.sendBeacon('/log', body); window.__moves = 0;
}, true);
"""


class FakeTopaz:
    def __init__(self, process_seconds=2.0):
        self.signed_in = True
        self.guest = False          # the tools shown without a sign-in, as Topaz does (seen 24 Dec 2026)
        self.ask_estimate = False   # the real page sometimes asks "Proceed without final credit estimates?" first
        self.testid = True          # the real send button carries data-testid="submit-button"
        self.file_status = 200      # what /api/files answers (the finished picture)
        self.scale_lag = 0          # ms before the scale chip shows a new choice (the real page lags a moment)
        self.scale_stuck = False    # the scale list ignores the click
        self.scale_miss = 0         # how many picks in the scale list are missed (a click while the list slides in)
        self.process_seconds = process_seconds
        self.runs = {}          # id -> {family, model, scale, file, size, started, out}
        self.clicks = []
        self.lock = threading.Lock()

    def app(self):
        def shell(body, title="Topaz Labs"):
            side = ('<aside><b>Topaz Labs</b><a href="/new">New</a><a href="#">My files</a><a href="#">Workflows</a>'
                    '<a href="#">Account</a><a href="#">Apps</a></aside>')
            # Like the real page (found 4 Dec 2026), hidden copies of the texts and buttons the driver looks for come
            # first in the page: a driver that takes the first match instead of the visible one waits forever.
            ghost = ('<div style="display:none" aria-hidden="true"><div>1 image attached</div><span>ctrl + enter</span>'
                     '<button>Upload</button><a href="/new">New</a><button>Download</button><h3>1 of 1 enhanced</h3>'
                     '<button>Wonder</button><button>2</button><button>Wonder 4</button></div>')
            if self.guest:
                side += '<button data-testid="page-header-login">Log in</button>'
            return HTMLResponse("<!DOCTYPE html><html><head><title>%s</title><style>%s</style></head><body>%s%s<main>%s</main>"
                                "<script>%s</script></body></html>" % (title, STYLE, ghost, side, body, PAGE_JS))

        async def root(request):
            if not self.signed_in:
                return HTMLResponse("<!DOCTYPE html><html><body><h1>Topaz Labs</h1><p>Log in to continue</p>"
                                    "<button>Log in</button><script>%s</script></body></html>" % PAGE_JS)
            return shell("<h1>Welcome back</h1>")

        async def new(request):
            if not self.signed_in:
                return RedirectResponse("/", status_code=302)
            data = json.dumps({"families": FAMILIES, "more": MORE, "ask": self.ask_estimate,
                               "lag": self.scale_lag, "stuck": self.scale_stuck, "miss": self.scale_miss})
            # Laid out like the real page (read from it on 4 Dec 2026): Topaz's own data-testid labels, the version
            # list's entries are not buttons, Bloom 2 has no version chip (creativity settings instead), and the More
            # menu lists models with a description and a use count.
            body = """
<div style="display:flex;justify-content:space-between;width:900px"><h2>New</h2><div><button data-testid="express-mode-image">Image</button> <button data-testid="express-mode-video">Video</button></div></div>
<h1>Image Enhance</h1>
<div class="tabs" id="tabs"></div>
<div class="box" id="box">
  <div id="top"><button id="up" data-testid="upload-button">Upload</button> <button data-testid="select-asset-button">Select asset</button> <span id="att"></span></div>
  <div id="drop" style="text-align:center;margin-top:120px;color:#888">Add assets to enhance</div>
  <input type="file" id="file" accept="image/*" style="display:none">
  <div class="chips" id="chips"></div>
  <span class="hint">ctrl + enter</span><button class="send" id="send" aria-label="undefinedButton"%s>&#8593;</button>
</div>
<div id="est" style="display:none;position:fixed;top:200px;left:500px;background:#fff;border:1px solid #999;padding:20px">
  <div class="content"><h2>Proceed without final credit estimates?</h2><p>We're still calculating credit costs.</p></div>
  <div><button id="est-no">Cancel</button> <button id="est-yes">Submit</button></div>
</div>
<script>
var D = %s, fam = 'Wonder', model = 'Wonder 4', scale = 1, file = null;
function slug(t) { return t.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''); }
function versions(f) { return f in D.families ? D.families[f] : D.more[f]; }
function closePop() { var old = document.querySelector('.pop'); if (old) old.remove(); }
function pop(title, items, anchor, pick) {             // like the real "hover-context": a heading, then plain rows
  closePop();
  var p = document.createElement('div'); p.className = 'pop hover-context interactive';
  var h = document.createElement('div'); h.textContent = title; h.style.fontWeight = '700'; p.appendChild(h);
  items.forEach(function(it){ var b = document.createElement('div'); b.className = 'opt'; b.textContent = it; b.style.cursor = 'pointer'; b.style.padding = '6px 4px';
    b.onclick = function(ev){ ev.stopPropagation(); pick(it); p.remove(); }; p.appendChild(b); });
  var r = anchor.getBoundingClientRect(); p.style.left = r.left + 'px'; p.style.top = (r.top - 170 + window.scrollY) + 'px';
  document.body.appendChild(p);
}
function moreMenu(anchor) {                             // like the real "more-menu": name, description, uses
  closePop();
  var p = document.createElement('div'); p.className = 'pop more-menu revealMoreMenu';
  Object.keys(D.more).forEach(function(f, i){
    var it = document.createElement('div'); it.className = 'more-item'; it.style.cursor = 'pointer'; it.style.padding = '6px 4px';
    it.innerHTML = '<div class="name"></div><div class="desc">Does something to images</div><div class="uses">' + (200 - i * 10) + '.4K</div>';
    it.querySelector('.name').textContent = f;
    it.onclick = function(ev){ ev.stopPropagation(); setFam(f); p.remove(); };
    p.appendChild(it);
  });
  var r = anchor.getBoundingClientRect(); p.style.left = (r.right + 10) + 'px'; p.style.top = (r.top + window.scrollY) + 'px';
  document.body.appendChild(p);
}
function tabs() {
  var t = document.getElementById('tabs'); t.innerHTML = '';
  var shown = Object.keys(D.families); if (!(fam in D.families)) shown = shown.concat([fam]);
  shown.forEach(function(f){ var b = document.createElement('button'); b.textContent = f; b.setAttribute('data-testid', 'workflow-tab-' + slug(f));
    if (f === fam) b.className = 'on'; b.onclick = function(){ setFam(f); }; t.appendChild(b); });
  var m = document.createElement('button'); m.textContent = 'More'; m.setAttribute('data-testid', 'workflow-more-button');
  m.onclick = function(e){ e.stopPropagation(); moreMenu(m); }; t.appendChild(m);
}
function chips() {
  var c = document.getElementById('chips'); c.innerHTML = '';
  var sc = document.createElement('button'); sc.id = 'scale'; sc.textContent = scale; sc.setAttribute('data-testid', 'param-scale');
  sc.onclick = function(e){ e.stopPropagation(); pop('Scale', ['6x','4x','2x','1x'], sc, function(s){ if (D.stuck) return; if (D.miss > 0) { D.miss--; return; } setTimeout(function(){ scale = parseInt(s); chips(); }, D.lag); }); };
  c.appendChild(sc);
  var v = versions(fam);
  if (v) {
    var mc = document.createElement('button'); mc.id = 'model'; mc.textContent = model; mc.setAttribute('data-testid', 'param-select-model');
    mc.onclick = function(e){ e.stopPropagation(); pop('Select model', v, mc, function(m){ model = m; chips(); }); };
    c.appendChild(mc);
  } else {                                              // Bloom 2 and friends: settings, no versions
    ['Yes', 'Subtle', '4', 'Yes'].forEach(function(t){ var b = document.createElement('button'); b.textContent = t; c.appendChild(b); });
  }
}
function setFam(f) { fam = f; var v = versions(f); model = v ? v[0] : f; tabs(); chips(); }
document.getElementById('up').onclick = function(){ document.getElementById('file').click(); };
document.getElementById('file').onchange = function(){ file = this.files[0]; if (!file) return;
  document.getElementById('att').textContent = '1\\n         image attached'; document.getElementById('drop').textContent = file.name; };
function send() {
  if (!file) return;
  var fd = new FormData(); fd.append('file', file); fd.append('family', fam); fd.append('model', model); fd.append('scale', scale);
  fetch('/api/run', {method: 'POST', body: fd}).then(function(r){ return r.json(); }).then(function(j){ location.href = '/run/' + j.id; });
}
function trySend() { if (!file) return; if (D.ask) { document.getElementById('est').style.display = 'block'; return; } send(); }
document.getElementById('est-yes').onclick = function(){ document.getElementById('est').style.display = 'none'; send(); };
document.getElementById('est-no').onclick = function(){ document.getElementById('est').style.display = 'none'; };
document.getElementById('send').onclick = trySend;
document.addEventListener('keydown', function(e){ if (e.ctrlKey && e.key === 'Enter') trySend(); if (e.key === 'Escape') closePop(); });
document.addEventListener('click', function(e){ var p = document.querySelector('.pop'); if (p && !p.contains(e.target)) p.remove(); });
tabs(); chips();
</script>""" % (' data-testid="submit-button"' if self.testid else '', data)
            resp = shell(body)
            resp.set_cookie("topaz_session", "signed-in")      # the sign-in, sent back with every request
            return resp

        async def run_page(request):
            r = self.runs.get(request.path_params["rid"])
            if not r:
                return HTMLResponse("not found", status_code=404)
            done = time.time() - r["started"] >= self.process_seconds
            pct = min(99, int((time.time() - r["started"]) / self.process_seconds * 100))
            if done:
                body = ('<div>1 image attached</div><div>%s</div><div>%s</div><h3>1 of 1 enhanced</h3>'
                        '<div><button id="dl">Download</button> <button id="dla">Download all</button></div>'
                        '<script>function go(){var a=document.createElement("a");a.href="/api/files/%s";'
                        'a.download="";document.body.appendChild(a);a.click();a.remove();}'
                        'document.getElementById("dl").onclick=go;document.getElementById("dla").onclick=go;</script>'
                        % (r["family"], r["model"], request.path_params["rid"]))
            else:
                body = ('<div>1 image attached</div><div>%s</div><div class="big">%d%%</div><span>Upscaling</span>'
                        '<h3>0 of 1 enhanced</h3><script>setTimeout(function(){location.reload();},700);</script>' % (r["model"], pct))
            return shell(body)

        async def api_run(request):
            form = await request.form()
            f = form.get("file")
            data = await f.read()
            rid = uuid.uuid4().hex[:10]
            with Image.open(io.BytesIO(data)) as im:
                size = im.size
            self.runs[rid] = {"family": form.get("family"), "model": form.get("model"), "scale": int(form.get("scale")),
                              "name": f.filename, "data": data, "size": size, "started": time.time()}
            return JSONResponse({"id": rid})

        async def api_download(request):
            # like the real page (4 Dec 2026): the picture comes from /api/files/<id>, sent with the sign-in cookie
            self.file_requests = getattr(self, "file_requests", 0) + 1
            self.file_cookie = request.cookies.get("topaz_session") == "signed-in"
            if not self.file_cookie:
                return JSONResponse({"error": "sign in"}, status_code=401)
            if self.file_status != 200:
                return JSONResponse({"error": "nope"}, status_code=self.file_status)
            r = self.runs.get(request.path_params["rid"])
            if not r or time.time() - r["started"] < self.process_seconds:
                return JSONResponse({"error": "not ready"}, status_code=409)
            with Image.open(io.BytesIO(r["data"])) as im:
                im = im.convert("RGBA" if "A" in im.mode else "RGB")
                out = im.resize((im.width * r["scale"], im.height * r["scale"]), Image.BICUBIC)
                buf = io.BytesIO()
                out.save(buf, "PNG", compress_level=1)
            base = r["name"].rsplit(".", 1)[0]
            return Response(buf.getvalue(), media_type="image/png", headers={
                "Content-Disposition": 'attachment; filename="%s-%s-%dx.png"' % (base, r["model"].replace(" ", "_"), r["scale"])})

        async def log(request):
            try:
                self.clicks.append(json.loads(await request.body()))
            except ValueError:
                pass
            return Response(status_code=204)

        return Starlette(routes=[Route("/", root), Route("/new", new), Route("/run/{rid}", run_page),
                                 Route("/api/run", api_run, methods=["POST"]), Route("/api/files/{rid}", api_download),
                                 Route("/log", log, methods=["POST"])])
