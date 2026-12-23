"""Driving the Topaz web app the way a person does, one picture per run.

The steps follow the page exactly as a person uses it:
  New -> model tab (Wonder, Bloom 2, ...; others under More) -> version chip (Wonder 4 ...) -> scale chip (2x/4x/6x)
  -> Upload (file picker) -> send -> wait for "1 of 1 enhanced" -> Download.
Every click moves the mouse to a random point inside the button along a curved path, and there are short,
varying pauses between steps. Text on the page, not its internal code, is used to find things, so small
redesigns don't break it. All page wording lives in WORDS so it is easy to adjust.
"""

import math
import os
import random
import re
import time

WORDS = {
    "new": "New",
    "more": "More",
    "upload": "Upload",
    "select_model": "Select model",
    "scale": "Scale",
    # the real page writes "1\n         image attached" (a line break and spaces between the words): 0.1.6
    "attached": re.compile(r"\b1\s+images?\s+attached\b", re.I),
    "estimate": re.compile(r"proceed\s+without\s+final\s+credit\s+estimates", re.I),
    "go_ahead": re.compile(r"^\s*(submit|proceed|continue|confirm|yes|enhance|start)\b", re.I),
    "enhanced": re.compile(r"(\d+)\s+of\s+(\d+)\s+enhanced", re.I),
    "percent": re.compile(r"(\d{1,3})\s*%"),
    "failed": re.compile(r"\b(failed|error)\b", re.I),
    "download": "Download",
    "signin": re.compile(r"\b(log ?in|sign ?in)\b", re.I),
}


class TopazError(Exception):
    pass


class NotSignedIn(TopazError):
    pass


class Human:
    """Pauses and mouse movement with a person's rhythm."""

    def __init__(self, page, delay=(0.6, 2.2), rng=None):
        self.page = page
        self.lo, self.hi = delay
        self.rng = rng or random.Random()
        self.x, self.y = 400.0, 300.0

    def pause(self, scale=1.0):
        # mostly short, sometimes a bit longer, like reading the page
        t = self.rng.uniform(self.lo, self.hi) * scale
        if self.rng.random() < 0.12:
            t += self.rng.uniform(0.5, 1.8) * scale
        time.sleep(t)
        return t

    def move_to(self, x, y):
        steps = self.rng.randint(14, 28)
        cx = (self.x + x) / 2 + self.rng.uniform(-80, 80)
        cy = (self.y + y) / 2 + self.rng.uniform(-60, 60)
        for i in range(1, steps + 1):
            t = i / steps
            t = t * t * (3 - 2 * t)                     # ease in and out
            px = (1 - t) ** 2 * self.x + 2 * (1 - t) * t * cx + t * t * x
            py = (1 - t) ** 2 * self.y + 2 * (1 - t) * t * cy + t * t * y
            self.page.mouse.move(px, py)
            time.sleep(self.rng.uniform(0.004, 0.02))
        self.x, self.y = x, y

    def click(self, locator, timeout=20000):
        locator.wait_for(state="visible", timeout=timeout)
        locator.scroll_into_view_if_needed(timeout=timeout)
        box = locator.bounding_box()
        if not box:
            raise TopazError("button has no position on the page")
        x = box["x"] + box["width"] * self.rng.uniform(0.3, 0.7)
        y = box["y"] + box["height"] * self.rng.uniform(0.35, 0.65)
        self.move_to(x, y)
        time.sleep(self.rng.uniform(0.05, 0.25))
        self.page.mouse.down()
        time.sleep(self.rng.uniform(0.04, 0.12))
        self.page.mouse.up()
        self.pause(0.6)

    def glance(self):
        """A small idle mouse drift, like someone looking at the page."""
        self.move_to(self.x + self.rng.uniform(-120, 120), max(5, self.y + self.rng.uniform(-80, 80)))


class TopazDriver:
    """One browser, signed in once and kept in <data>/browser. Methods must be called from one thread."""

    def __init__(self, data_dir, url, delay=(0.6, 2.2), headless=None, browser_path=None, rng=None):
        self.data_dir = data_dir
        self.url = url
        self.delay = tuple(delay)
        self.headless = (os.environ.get("DISPLAY") is None) if headless is None else headless
        self.browser_path = browser_path
        self.rng = rng or random.Random()
        self.pw = self.ctx = self.page = self.human = None

    # -- finding things on the page: only what a person can see. The real Topaz page keeps hidden copies of some
    # texts ("1 image attached" among them) earlier in the page; the first match was a hidden one and the driver
    # waited for it forever (0.1.6).
    def _text_of(self, *a, **k):
        return self.page.get_by_text(*a, **k).filter(visible=True)

    def _role(self, *a, **k):
        return self.page.get_by_role(*a, **k).filter(visible=True)

    # -- browser
    def start(self):
        if self.ctx:
            return
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        opts = dict(headless=self.headless, viewport={"width": 1600, "height": 960}, accept_downloads=False,
                    locale="en-US", args=["--disable-blink-features=AutomationControlled"])
        if self.browser_path:
            opts["executable_path"] = self.browser_path
        # accept_downloads=False (0.2.5): see download(); the browser's own downloader crashed it on the server
        self.ctx = self.pw.chromium.launch_persistent_context(os.path.join(self.data_dir, "browser"), **opts)
        self.closed = False
        self.ctx.on("close", lambda *a: setattr(self, "closed", True))     # the window closed in the browser view
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.human = Human(self.page, self.delay, self.rng)

    def show(self):
        """For signing in through the browser view: make sure the browser is open with a Topaz tab. Safe to repeat
        (the view reconnects, the button is pressed twice): a tab that already shows a page, a half-typed sign-in
        included, is left as it is. A closed tab or window is opened again."""
        if self.ctx is not None and getattr(self, "closed", False):
            try:
                self.stop()
            except Exception:
                self.pw = self.ctx = self.page = self.human = None
        self.start()
        if self.page is None or self.page.is_closed():
            self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
            self.human = Human(self.page, self.delay, self.rng)
        if (self.page.url or "about:blank") in ("about:blank", ""):
            self._goto(self.url)
            return True
        return False

    def stop(self):
        try:
            if self.ctx:
                self.ctx.close()
        finally:
            if self.pw:
                self.pw.stop()
            self.pw = self.ctx = self.page = self.human = None

    def _goto(self, url):
        for attempt in range(3):
            try:
                self.page.goto(url, wait_until="domcontentloaded", timeout=60000)
                break
            except Exception as e:                    # 0.2.3: the page moved on by itself just then (a refresh): again
                if "interrupted by another navigation" not in str(e) or attempt == 2:
                    raise
                self.page.wait_for_timeout(400)
        try:
            self.page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        self.human.pause(0.8)

    def _text(self):
        try:
            return self.page.inner_text("body", timeout=10000)
        except Exception:
            return ""

    def _guest(self):
        """0.3.1: Topaz shows its tools to visitors too, with a Log in button at the top and a sign-up window."""
        return self._testid("page-header-login").count() + self._testid("sign-up-button").count() > 0

    def signed_in(self):
        self.start()
        self._goto(self.url)
        if self._guest():
            return False
        return self._text_of(WORDS["new"], exact=True).count() > 0 and \
            self._text_of(WORDS["upload"], exact=True).count() + \
            self._role("button", name=WORDS["new"]).count() + \
            self._role("link", name=WORDS["new"]).count() > 0

    # -- reading the model list
    def models(self, include_more=True):
        """{family: [versions]} as the page shows them right now. The main row's models, then (include_more) the
        ones under More. A model without a version list (Bloom 2) is listed with itself as its only version."""
        self.start()
        self._open_new()
        out = {}
        for name in self._family_tabs():
            self.human.click(self._tab(name))
            out[name] = self._read_versions() or [name]
        if include_more:
            for name in self._more_families():
                try:
                    self._pick_from_more(name)
                    out[name] = self._read_versions() or [name]
                except TopazError:
                    continue
        return out

    # -- finding the controls: Topaz's own data-testid labels first (read from the real page, 4 Dec 2026), the
    # layout as it looks otherwise (0.2.3)
    @staticmethod
    def _slug(text):
        return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")

    def _testid(self, tid):
        return self.page.locator('[data-testid="%s"]' % tid).filter(visible=True)

    def _family_tabs(self):
        """The model tabs on the main row."""
        tabs = self.page.locator('[data-testid^="workflow-tab-"]').filter(visible=True)
        if tabs.count():
            return [t.strip() for t in tabs.all_inner_texts() if t.strip()]
        more = self._role("button", name=re.compile(r"^\s*%s\b" % WORDS["more"]))
        if more.count() == 0:
            return ["Wonder", "Bloom 2"]
        row = more.first.locator("xpath=..")
        names = [t.strip() for t in row.get_by_role("button").filter(visible=True).all_inner_texts()]
        return [n for n in names if n and not n.startswith(WORDS["more"])] or ["Wonder", "Bloom 2"]

    def _more_button(self):
        b = self._testid("workflow-more-button")
        return b if b.count() else self._role("button", name=re.compile(r"^\s*%s\b" % WORDS["more"]))

    def _more_menu(self):
        """Opens More; returns its menu."""
        btn = self._more_button()
        if btn.count() == 0:
            raise TopazError("the More button was not found")
        self.human.click(btn.first)
        menu = self.page.locator('[class*="more-menu"]').filter(visible=True)
        try:
            menu.first.wait_for(timeout=8000)
        except Exception:
            raise TopazError("the More menu did not open")
        return menu.first

    @staticmethod
    def _entry_names(text):
        """The names in the More menu's text: each model is name / description / use count ("224.2K")."""
        lines = [l.strip() for l in (text or "").split("\n") if l.strip()]
        names, i = [], 0
        while i < len(lines):
            if i + 2 < len(lines) and re.fullmatch(r"[\d.,]+\s*[KkMm]?", lines[i + 2]):
                names.append(lines[i]); i += 3
            elif i + 1 < len(lines) and re.fullmatch(r"[\d.,]+\s*[KkMm]?", lines[i + 1]):
                names.append(lines[i]); i += 2
            else:
                i += 1
        return names

    def _more_families(self):
        try:
            menu = self._more_menu()
        except TopazError:
            return []
        names = self._entry_names(menu.inner_text())
        self.page.keyboard.press("Escape")
        self.human.pause(0.4)
        return names

    def _pick_from_more(self, family):
        menu = self._more_menu()
        item = menu.get_by_text(family, exact=True).filter(visible=True)
        if item.count() == 0:
            self.page.keyboard.press("Escape")
            raise TopazError("Topaz has no model called %s" % family)
        self.human.click(item.first)
        self.human.pause(0.6)

    # -- the steps
    def _open_new(self):
        self._goto(self.url)
        if self._guest() or (WORDS["signin"].search(self._text())
                             and self._text_of(WORDS["new"], exact=True).count() == 0):
            raise NotSignedIn("Topaz is not signed in: open Foto Scale > Topaz and sign in once")
        new = self._role("link", name=WORDS["new"], exact=True)
        if new.count() == 0:
            new = self._text_of(WORDS["new"], exact=True)
        self.human.click(new.first)

    def _tab(self, family):
        t = self._testid("workflow-tab-" + self._slug(family))
        if t.count():
            return t.first
        t = self._role("button", name=family, exact=True)
        return t.first if t.count() else self._text_of(family, exact=True).first

    def _popover(self, heading):
        h = self._text_of(heading, exact=True)
        if h.count() == 0:
            return None
        # the real page: div.hover-context holding the heading and plain rows; else the nearest box with rows
        box = h.first.locator("xpath=ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' hover-context ') "
                              "or @role='dialog' or @role='menu' or @role='listbox'][1]")
        if box.count():
            return box.first
        return h.first.locator("xpath=ancestor::*[count(.//*[normalize-space(text())]) > 1][1]")

    def _wait_popover(self, heading, wait=4.0):
        end = time.time() + wait
        while True:
            pop = self._popover(heading)
            if pop is not None or time.time() > end:
                return pop
            time.sleep(0.2)

    def _rows(self, pop, heading):
        return [l.strip() for l in (pop.inner_text() or "").split("\n") if l.strip() and l.strip() != heading]

    def _read_versions(self):
        chip = self._version_chip()
        if chip is None:
            return []
        self.human.click(chip)
        pop = self._popover(WORDS["select_model"])
        versions = self._rows(pop, WORDS["select_model"]) if pop is not None else []
        self.page.keyboard.press("Escape")
        self.human.pause(0.4)
        return versions

    def _chips(self):
        """(scale chip, model chip) under the picture area: the scale chip shows only a number (1, 2, 4, 6)
        and the model chip is the button right after it."""
        buttons = self._role("button")
        for i in range(buttons.count()):
            b = buttons.nth(i)
            try:
                if re.fullmatch(r"\s*\d\s*", b.inner_text(timeout=1000) or "") and b.is_visible():
                    nxt = b.locator("xpath=following-sibling::*[self::button or .//button][1]")
                    return b, (nxt.first if nxt.count() else None)
            except Exception:
                continue
        return None, None

    def _version_chip(self):
        c = self._testid("param-select-model")
        if c.count():
            return c.first
        if self._testid("param-scale").count():          # labelled page without a model chip: no versions (Bloom 2)
            return None
        return self._chips()[1]

    def _scale_chip(self):
        c = self._testid("param-scale")
        return c.first if c.count() else self._chips()[0]

    def choose_model(self, family, model):
        tab = self._tab(family)
        if tab.count() and tab.is_visible():
            self.human.click(tab)
        else:                                         # not on the main row: it lives under More
            self._pick_from_more(family)
        chip = self._version_chip()
        if chip is None:
            if model != family:
                raise TopazError("%s has no versions on Topaz (asked for %s)" % (family, model))
            return
        if (chip.inner_text() or "").strip() != model:
            self.human.click(chip)
            pop = self._popover(WORDS["select_model"])
            if pop is None:
                raise TopazError("the model list did not open")
            opt = pop.get_by_text(model, exact=True).filter(visible=True)
            if opt.count() == 0:
                self.page.keyboard.press("Escape")
                raise TopazError("Topaz has no model called %s under %s" % (model, family))
            self.human.click(opt.first)

    def choose_scale(self, factor):
        chip = self._scale_chip()
        if chip is None:
            raise TopazError("scale button not found")
        if (chip.inner_text() or "").strip() == str(factor):
            return
        # The real page slides the list in and updates the chip a moment after the click; a click made while the list
        # is still moving can miss (seen 4 Dec 2026). So: let it settle, click, check the chip, and try once more.
        for _ in range(2):
            pop = self._popover(WORDS["scale"])
            if pop is None:
                self.human.click(self._scale_chip())
                pop = self._wait_popover(WORDS["scale"])
                if pop is None:
                    raise TopazError("the scale list did not open")
            time.sleep(0.8)
            self.human.click(pop.get_by_text("%dx" % factor, exact=True).filter(visible=True).first)
            deadline = time.time() + 4
            while time.time() < deadline:
                chip = self._scale_chip()
                if chip is not None and (chip.inner_text() or "").strip() == str(factor):
                    return
                time.sleep(0.25)
        raise TopazError("the scale did not change to %dx" % factor)

    def submit(self, path, factor, family="Wonder", model="Wonder 4"):
        """Start one run for one picture. Returns the run's address, used to check on it later."""
        self.start()
        self._open_new()
        self.choose_model(family, model)
        self.choose_scale(factor)
        with self.page.expect_file_chooser(timeout=20000) as fc:
            self.human.click(self._role("button", name=WORDS["upload"]).first)
        self.human.pause(0.7)                        # picking the file in the dialog
        fc.value.set_files(path)
        self._text_of(WORDS["attached"]).first.wait_for(timeout=120000)
        self.human.pause()
        before = self.page.url
        # the send button: the real page marks it data-testid="submit-button"; else the button after "ctrl + enter"
        send = self.page.locator('[data-testid="submit-button"]').filter(visible=True)
        if not send.count():
            hint = self._text_of(re.compile(r"ctrl\s*\+\s*enter", re.I))
            send = hint.first.locator("xpath=following::button[1]") if hint.count() else hint
        if send.count():
            self.human.click(send.first)
        else:
            self.page.keyboard.press("Control+Enter")
        self._confirm_estimate(before)
        self.page.wait_for_function("u => location.href !== u", arg=before, timeout=60000)
        self._text_of(WORDS["enhanced"]).first.wait_for(timeout=60000)
        self.human.pause(0.5)
        return self.page.url

    def _confirm_estimate(self, before, wait=6.0):
        """Topaz sometimes asks "Proceed without final credit estimates?" before starting a run (the price is still
        being worked out). A person reads it and goes ahead; so does Foto Scale. Nothing asked: nothing done."""
        end = time.time() + wait
        while time.time() < end:
            if self.page.url != before:
                return False
            box = self._text_of(WORDS["estimate"])
            if box.count():
                dlg = box.first.locator("xpath=ancestor::*[.//button][1]")
                for _ in range(3):                   # the buttons can sit one level further out
                    btns = dlg.get_by_role("button").filter(visible=True)
                    go = btns.filter(has_text=WORDS["go_ahead"])
                    if go.count():
                        self.human.pause(0.6)
                        self.human.click(go.first)
                        return True
                    dlg = dlg.locator("xpath=..")
                raise TopazError("Topaz asked to proceed without final credit estimates, but its button was not found")
            self.page.wait_for_timeout(300)
        return False

    def check(self, run_url):
        """{'state': 'processing'|'done'|'failed', 'percent': int|None}"""
        self.start()
        if self.page.url != run_url:
            self._goto(run_url)
        else:
            self.human.glance()
        text = self._text()
        m = WORDS["enhanced"].search(text)
        if m and int(m.group(1)) >= int(m.group(2)) > 0:
            return {"state": "done", "percent": 100}
        if WORDS["failed"].search(text) and not m:
            return {"state": "failed", "percent": None}
        p = WORDS["percent"].search(text)
        return {"state": "processing", "percent": int(p.group(1)) if p else None}

    def download(self, run_url, dst_dir, wait=180.0):
        """Press Download on the run's page and save the picture. 0.2.5: the browser never downloads anything itself
        (it is started with downloads turned off): on the server Chromium crashed (signal 11) a moment after every
        download began, which closed the whole browser (4 Dec 2026). Pressing Download still tells us the picture's
        address and name; Foto Scale then fetches it with the browser's own sign-in and writes it."""
        self.start()
        if self.page.url != run_url:
            self._goto(run_url)
        btn = self._role("button", name=WORDS["download"], exact=True)
        if btn.count() == 0:
            btn = self._text_of(WORDS["download"], exact=True)
        try:
            with self.page.expect_download(timeout=int(min(wait, 60) * 1000)) as dl:
                self.human.click(btn.first)
        except Exception as e:
            if "Timeout" in type(e).__name__ or "Timeout" in str(e):
                raise TopazError("Topaz did not offer the picture after Download was pressed")
            raise
        d = dl.value
        url, name = d.url, _attachment_name('filename="%s"' % (d.suggested_filename or ""), d.url)
        try:
            d.cancel()
        except Exception:
            pass
        r = self.ctx.request.get(url, timeout=int(wait * 1000), fail_on_status_code=False)
        try:
            if not r.ok:
                raise TopazError("Topaz answered %d for the picture" % r.status)
            body = r.body()
        finally:
            r.dispose()
        if not body:
            raise TopazError("Topaz sent an empty picture")
        dst = os.path.join(dst_dir, "topaz-" + name)
        with open(dst + ".part", "wb") as f:
            f.write(body)
        os.replace(dst + ".part", dst)
        self.human.pause(0.6)
        return dst


def _attachment_name(disposition, url):
    """The file name from a Content-Disposition header (filename*=UTF-8''... or filename="..."), else the address."""
    from urllib.parse import unquote, urlparse
    m = re.search(r"filename\*\s*=\s*[^']*''([^;]+)", disposition or "", re.I)
    name = unquote(m.group(1).strip().strip('"')) if m else ""
    if not name:
        m = re.search(r'filename\s*=\s*"([^"]*)"', disposition or "", re.I) or re.search(r"filename\s*=\s*([^;]+)", disposition or "", re.I)
        name = m.group(1).strip() if m else ""
    if not name:
        name = os.path.basename(urlparse(url).path)
    name = os.path.basename(name.replace("\\", "/")).strip().lstrip(".")
    name = re.sub(r"[\x00-\x1f/:*?\"<>|]", "", name)[:120]
    return name or "result.png"


def human_gap(rng=None, lo=4.0, hi=14.0):
    """Seconds to wait before starting the next run (a person does not start runs back to back)."""
    r = rng or random
    return r.uniform(lo, hi)


def ease(t):
    return 0.5 - math.cos(math.pi * t) / 2
