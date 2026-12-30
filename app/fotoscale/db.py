"""Jobs, kept in SQLite (<data>/jobs.db)."""

import json
import os
import re
import sqlite3
import threading
import time

# The order a job moves through. "waiting" is for the PC with Gigapixel; saving and reducing skip it.
STATES = ["queued", "waiting", "upscaling", "upscaled", "finished", "failed"]
ACTIVE = ["queued", "waiting", "upscaling", "upscaled"]

COLUMNS = {
    "mode": "TEXT", "album_id": "TEXT", "album_name": "TEXT", "source_url": "TEXT", "page_url": "TEXT",
    "filename": "TEXT", "state": "TEXT", "note": "TEXT", "error": "TEXT", "attempts": "INTEGER DEFAULT 0",
    "next_try": "REAL DEFAULT 0", "orig_asset": "TEXT", "final_asset": "TEXT", "width": "INTEGER",
    "height": "INTEGER", "factor": "INTEGER", "in_immich": "INTEGER DEFAULT 0", "fmt": "TEXT", "alpha": "INTEGER DEFAULT 0", "taken": "TEXT", "created": "REAL",
    "updated": "REAL", "finished": "REAL", "model": "TEXT",
    # more albums for the result (ids, comma between them), and whether the original goes to the trash
    "more_albums": "TEXT", "drop_original": "INTEGER DEFAULT 0",
    # the file before and after it is made smaller
    "reduced_from_mb": "REAL", "reduced_mb": "REAL",
}


class Jobs:
    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "jobs.db")
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY AUTOINCREMENT)")
            have = {r[1] for r in self.conn.execute("PRAGMA table_info(jobs)")}
            for col, typ in COLUMNS.items():          # new columns are added in place, old data is kept
                if col not in have:
                    self.conn.execute("ALTER TABLE jobs ADD COLUMN %s %s" % (col, typ))
            self.conn.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                              "job INTEGER, at REAL, text TEXT)")
            # 0.5.1: which tag in Immich belongs to which album, so a renamed album is recognised
            self.conn.execute("CREATE TABLE IF NOT EXISTS album_tags (album TEXT, mode TEXT, label TEXT, "
                              "removed INTEGER DEFAULT 0, PRIMARY KEY (album, mode))")
            # 0.4.0: Topaz's website is gone; what was on its way there goes to Gigapixel from the start.
            self.conn.execute("UPDATE jobs SET mode='upscale_reduce' WHERE mode='process'")
            self.conn.execute("UPDATE jobs SET mode='save' WHERE mode='send'")
            self.conn.execute("UPDATE jobs SET state='waiting' WHERE state IN ('downloaded', 'downscaled')")
            # 0.6.4: both sizes of pictures from before, which were only in what happened to them
            if have and "reduced_from_mb" not in have:
                for r in self.conn.execute("SELECT job, text FROM events WHERE text LIKE 'Reduced from %' ORDER BY id").fetchall():
                    sizes = re.fullmatch(r"Reduced from ([\d.]+) to ([\d.]+) MB", r["text"])
                    if sizes:
                        self.conn.execute("UPDATE jobs SET reduced_from_mb=?, reduced_mb=? WHERE id=? AND state='finished'",
                                          (float(sizes[1]), float(sizes[2]), r["job"]))
            self.conn.commit()

    def add(self, **f):
        f = {k: v for k, v in f.items() if k in COLUMNS}
        now = time.time()
        f.setdefault("state", "queued")
        f["created"] = f["updated"] = now
        with self.lock:
            cur = self.conn.execute("INSERT INTO jobs (%s) VALUES (%s)" % (",".join(f), ",".join("?" * len(f))),
                                    list(f.values()))
            self.conn.commit()
            jid = cur.lastrowid
        self.event(jid, "Added (%s)" % f.get("mode", "?"))
        return jid

    def get(self, jid):
        with self.lock:
            r = self.conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        return dict(r) if r else None

    def update(self, jid, **f):
        f = {k: v for k, v in f.items() if k in COLUMNS}
        if not f:
            return
        f["updated"] = time.time()
        with self.lock:
            self.conn.execute("UPDATE jobs SET %s WHERE id=?" % ",".join("%s=?" % k for k in f), list(f.values()) + [jid])
            self.conn.commit()

    def delete(self, jid):
        with self.lock:
            self.conn.execute("DELETE FROM jobs WHERE id=?", (jid,))
            self.conn.execute("DELETE FROM events WHERE job=?", (jid,))
            self.conn.commit()

    def list(self, limit=100, states=None):
        q, args = "SELECT * FROM jobs", []
        if states:
            q += " WHERE state IN (%s)" % ",".join("?" * len(states))
            args += list(states)
        q += " ORDER BY id DESC LIMIT ?"
        with self.lock:
            return [dict(r) for r in self.conn.execute(q, args + [limit])]

    VIEWS = {"todo": ACTIVE, "finished": ["finished"], "failed": ["failed"]}

    def page(self, view, page, per):
        """One page of a view: (jobs, page, pages). To do: in the order it is done; the others: the last one first."""
        states = self.VIEWS[view]
        marks = ",".join("?" * len(states))
        order = ("CASE state WHEN 'upscaled' THEN 0 WHEN 'upscaling' THEN 1 WHEN 'waiting' THEN 2 ELSE 3 END, id"
                 if view == "todo" else "COALESCE(finished, updated) DESC, id DESC")
        with self.lock:
            total = self.conn.execute("SELECT COUNT(*) FROM jobs WHERE state IN (%s)" % marks, states).fetchone()[0]
            pages = max(1, -(-total // per))
            page = min(max(1, page), pages)
            rows = self.conn.execute("SELECT * FROM jobs WHERE state IN (%s) ORDER BY %s LIMIT ? OFFSET ?" % (marks, order),
                                     states + [per, (page - 1) * per])
            jobs = [dict(r) for r in rows]
            # Topaz works on two at once, in the order they came in.
            at_work = {r[0] for r in self.conn.execute("SELECT id FROM jobs WHERE state='upscaling' ORDER BY id LIMIT 2")}
        for j in jobs:
            j["queued_there"] = j["state"] == "upscaling" and j["id"] not in at_work
        return jobs, page, pages

    def last_progress(self):
        """When upscaling last got anywhere, or a picture came in for it."""
        with self.lock:
            return self.conn.execute("SELECT MAX(CASE state WHEN 'waiting' THEN created ELSE updated END) FROM jobs "
                                     "WHERE state IN ('waiting', 'upscaling', 'upscaled', 'finished') "
                                     "AND mode LIKE 'upscale%'").fetchone()[0] or 0

    def queue(self, finished=60):
        """What is still to do, in the order it is done, then what failed, then the last finished ones."""
        order = ["upscaling", "upscaled", "queued", "waiting"]
        with self.lock:
            todo = [dict(r) for r in self.conn.execute(
                "SELECT * FROM jobs WHERE state IN (?,?,?,?) ORDER BY id", order)]
            failed = [dict(r) for r in self.conn.execute("SELECT * FROM jobs WHERE state='failed' ORDER BY id DESC")]
        todo.sort(key=lambda j: order.index(j["state"]))
        return todo + failed + self.list(finished, ["finished"])

    def ready(self, state, now=None):
        """Jobs in `state` whose retry wait is over, oldest first."""
        with self.lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM jobs WHERE state=? AND next_try<=? ORDER BY id", (state, now or time.time()))]

    def busy_with(self, asset):
        """Whether a job for this Immich picture is still on its way."""
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM jobs WHERE orig_asset=? AND state IN (%s)"
                                     % ",".join("?" * len(ACTIVE)), [asset] + ACTIVE).fetchone()[0] > 0

    def album_tags(self):
        with self.lock:
            return [dict(r) for r in self.conn.execute("SELECT * FROM album_tags")]

    def keep_album_tag(self, album, mode, label, removed=0):
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO album_tags VALUES (?,?,?,?)", (album, mode, label, removed))
            self.conn.commit()

    def forget_album_tag(self, album, mode):
        with self.lock:
            self.conn.execute("DELETE FROM album_tags WHERE album=? AND mode=?", (album, mode))
            self.conn.commit()

    def work_on(self, asset):
        """The newest job, other than saving, that made something of this picture or made it itself."""
        with self.lock:
            r = self.conn.execute("SELECT * FROM jobs WHERE (orig_asset=? OR final_asset=?) AND mode!='save' "
                                  "ORDER BY id DESC LIMIT 1", (asset, asset)).fetchone()
        return dict(r) if r else None

    def saved_into(self, asset):
        """The album this picture was put into when it was saved: (id, name) or None."""
        with self.lock:
            r = self.conn.execute("SELECT album_id, album_name FROM jobs WHERE orig_asset=? AND in_immich=0 "
                                  "AND album_id IS NOT NULL ORDER BY id DESC LIMIT 1", (asset,)).fetchone()
        return (r[0], r[1]) if r else None

    def count(self, state):
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM jobs WHERE state=?", (state,)).fetchone()[0]

    def counts(self):
        with self.lock:
            rows = self.conn.execute("SELECT state, COUNT(*) FROM jobs GROUP BY state").fetchall()
        out = {s: 0 for s in STATES}
        out.update({r[0]: r[1] for r in rows})
        return out

    def event(self, jid, text):
        with self.lock:
            self.conn.execute("INSERT INTO events (job, at, text) VALUES (?,?,?)", (jid, time.time(), str(text)[:500]))
            self.conn.commit()

    def events(self, jid, limit=50):
        with self.lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT at, text FROM events WHERE job=? ORDER BY id DESC LIMIT ?", (jid, limit))]

    def close(self):
        with self.lock:
            self.conn.close()


def to_json(job):
    return json.loads(json.dumps(job, default=str))
