"""df-sync: laptop/desktop sync — merge, conflicts, tombstones, auth, pairing, stores, and a two-server run."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import atelier_brain as B
import atelier_scheduler as SCH
import atelier_sync as S
import db
import jarvis_engine as je

ROOT = Path(__file__).resolve().parent.parent
_ENV_SECRETS = ("OPENROUTER_API_KEY", "ATELIER_CLOUD_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "FISH_API_KEY",
                "ATELIER_CALENDAR_ICS_URL", "ATELIER_IMAP_PASSWORD")


class Node:
    """One machine's data (DB, vault, settings, sync state) in a temp dir; `with node:` makes it current."""

    def __init__(self, name: str) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dbp = self.root / "papers_db.sqlite"
        db.init_db(self.dbp)
        self.name = name
        self._stack: list[contextlib.ExitStack] = []
        with self:
            S.save({"device_name": name})
            self.id = S.load()["device_id"]

    def __enter__(self) -> "Node":
        st = contextlib.ExitStack()
        real = _REAL_CONN
        vault = self.root / "vault"
        dbp = self.dbp

        def conn(*a, **k):
            return real(a[0] if a else dbp)

        for p in (mock.patch.object(db, "ROOT_DIR", self.root), mock.patch.object(db, "DB_PATH", dbp),
                  mock.patch.object(db, "VAULT_DIR", vault), mock.patch.object(je, "VAULT_DIR", vault),
                  mock.patch.object(db, "get_connection", conn),
                  mock.patch.object(B, "SETTINGS_PATH", self.root / "companion_settings.json"),
                  mock.patch.object(B, "SECRETS_PATH", self.root / ".companion_secrets.json"),
                  mock.patch.object(B, "_keyring", lambda: None), mock.patch.object(S, "_keyring", lambda: None)):
            st.enter_context(p)
        self._stack.append(st)
        return self

    def __exit__(self, *a) -> None:
        self._stack.pop().close()

    def conn(self):
        return db.get_connection(self.dbp)


_REAL_CONN = db.get_connection


def _pair_in_process(hub: Node, client: Node) -> None:
    """Run the real pairing code with the HTTP hop replaced by a direct call into the hub's handler."""
    with hub:
        S.save({"enabled": True, "role": "hub"})
        code = S.open_pairing()["code"]

    class Resp:
        def __init__(self, data: bytes) -> None:
            self.data, self.headers = data, {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n: int = -1) -> bytes:
            return self.data

    class Opener:
        def open(self, req, timeout=0):
            body = json.loads(req.data.decode())
            with hub:
                st, out = S.handle_pair("192.168.1.30", body)
            if st != 200:
                raise urllib.error.HTTPError(req.full_url, st, "no", {}, None)
            return Resp(json.dumps(out).encode())

    with client, mock.patch.object(S, "_opener", lambda: Opener()), mock.patch.object(S, "kick", lambda: None):
        S.pair("192.168.1.20", code)


def _route(hub: Node):
    def post(url, path, dev, secret, payload, timeout=30):
        with hub:
            st, out = S.handle_exchange(dev, "192.168.1.30", json.loads(json.dumps(payload)))
        if st != 200:
            raise RuntimeError(out.get("error"))
        return json.loads(json.dumps(out))
    return post


class Pair(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {k: "" for k in _ENV_SECRETS})
        env.start()
        self.addCleanup(env.stop)
        self.hub, self.lap = Node("Desktop"), Node("Laptop")
        self.addCleanup(self.hub.tmp.cleanup)
        self.addCleanup(self.lap.tmp.cleanup)
        _pair_in_process(self.hub, self.lap)
        p = mock.patch.object(S, "_signed_post", _route(self.hub))
        p.start()
        self.addCleanup(p.stop)

    def sync(self) -> dict:
        with self.lap:
            r = S.sync_now()
        self.assertTrue(r["ok"], r)
        return r


# ---------------------------------------------------------------------------
class TestMerge(unittest.TestCase):
    def setUp(self):
        self.n = Node("A")
        self.addCleanup(self.n.tmp.cleanup)

    def item(self, key, val, ts, dev="peer", deleted=False):
        return {"kind": "memories", "key": key, "ts": ts, "dev": dev, "deleted": deleted, "value": None if deleted else val}

    def test_newer_wins_older_skipped_and_ties_by_device(self):
        v1 = {"category": "fact", "key": "", "content": "I study plasma physics", "status": "active"}
        key = S.Memories._k("fact", v1["content"])
        with self.n, self.n.conn() as c:
            S.ensure(c)
            st = S.merge(c, [self.item(key, v1, 100.0)], src="peer", unseen_after=0)
            self.assertEqual(st["applied"], 1)
            self.assertEqual(c.execute("SELECT status FROM jarvis_memory").fetchone()[0], "active")
            old = dict(v1, status="done")
            self.assertEqual(S.merge(c, [self.item(key, old, 50.0)], src="peer", unseen_after=0)["applied"], 0)
            self.assertEqual(S.merge(c, [self.item(key, old, 100.0, dev="aaa")], src="peer", unseen_after=0)["applied"], 0)
            self.assertEqual(S.merge(c, [self.item(key, old, 100.0, dev="zzz")], src="peer", unseen_after=0)["applied"], 1)
            self.assertEqual(c.execute("SELECT status FROM jarvis_memory").fetchone()[0], "done")
            # tombstone removes it, and a stale re-add doesn't resurrect it
            self.assertEqual(S.merge(c, [self.item(key, None, 200.0, deleted=True)], src="peer", unseen_after=0)["applied"], 1)
            self.assertIsNone(c.execute("SELECT 1 FROM jarvis_memory").fetchone())
            self.assertEqual(S.merge(c, [self.item(key, v1, 150.0)], src="peer", unseen_after=0)["applied"], 0)
            self.assertIsNone(c.execute("SELECT 1 FROM jarvis_memory").fetchone())

    def test_refresh_records_changes_and_tombstones(self):
        with self.n, self.n.conn() as c:
            S.ensure(c)
            m = je.add_memory(c, "Calc III is on Tuesdays", category="fact")
            self.assertGreaterEqual(S.refresh(c)["changed"], 1)
            self.assertEqual(S.refresh(c)["changed"], 0)  # nothing new
            je.delete_memory(c, m["id"])
            self.assertEqual(S.refresh(c)["deleted"], 1)
            row = c.execute("SELECT deleted, value FROM sync_items WHERE kind = 'memories'").fetchone()
            self.assertEqual((row[0], row[1]), (1, None))

    def test_bad_items_are_skipped(self):
        with self.n, self.n.conn() as c:
            S.ensure(c)
            bad = [{"kind": "nope", "key": "x", "ts": 1, "dev": "d"}, {"kind": "notes", "key": "", "ts": 1, "dev": "d"},
                   {"kind": "notes", "key": "x.md", "ts": float("nan"), "dev": "d", "value": {"text": "x"}},
                   {"kind": "notes", "key": "../../evil.md", "ts": 5, "dev": "d", "value": {"text": "x"}},
                   {"kind": "notes", "key": ".obsidian/x.md", "ts": 5, "dev": "d", "value": {"text": "x"}}]
            st = S.merge(c, bad, src="peer", unseen_after=0)
            self.assertEqual(st["applied"], 0)
            self.assertFalse((self.n.root / "evil.md").exists())

    def test_setting_filters(self):
        with self.n:
            self.assertTrue(S.setting_syncs("companion_outfit"))
            self.assertTrue(S.setting_syncs("city"))
            for k in ("mic_device", "hotkey", "local_model", "fish_api_key", "has_fish_api_key", "imap_password", "whisper_device"):
                self.assertFalse(S.setting_syncs(k), k)


# ---------------------------------------------------------------------------
class TestAuth(unittest.TestCase):
    def setUp(self):
        self.n = Node("Hub")
        self.addCleanup(self.n.tmp.cleanup)
        self.sec = os.urandom(32).hex()
        with self.n:
            S._put_secret("lap123456", self.sec)
            d = S._peers()
            d["peers"]["lap123456"]["role"] = "client"
            S._write_peers(d)

    def check(self, ip, hdr, body=b"{}", path="/sync/exchange"):
        with self.n:
            return S.verify_request(ip, "POST", path, hdr, body)

    def test_good_bad_replay_ip_skew(self):
        h = S.sign_request("lap123456", self.sec, "POST", "/sync/exchange", b"{}")
        self.assertEqual(self.check("192.168.1.30", h)[0], 200)
        self.assertEqual(self.check("192.168.1.30", h)[1], "Replayed request")
        h = S.sign_request("lap123456", self.sec, "POST", "/sync/exchange", b"{}")
        self.assertEqual(self.check("8.8.8.8", h)[0], 403)
        self.assertEqual(self.check("100.64.1.2", h)[0], 403)
        self.assertEqual(self.check("10.0.0.5", h, body=b'{"x":1}')[0], 401)  # body tampered
        self.assertEqual(self.check("10.0.0.5", h, path="/sync/pair")[0], 401)
        wrong = S.sign_request("lap123456", os.urandom(32).hex(), "POST", "/sync/exchange", b"{}")
        self.assertEqual(self.check("10.0.0.6", wrong)[0], 401)
        stranger = S.sign_request("someoneelse", self.sec, "POST", "/sync/exchange", b"{}")
        self.assertEqual(self.check("10.0.0.6", stranger)[0], 401)
        old = S.sign_request("lap123456", self.sec, "POST", "/sync/exchange", b"{}", now=time.time() - 3600)
        self.assertIn("clocks differ", self.check("10.0.0.7", old)[1])

    def test_lockout_after_failures(self):
        bad = S.sign_request("lap123456", "00" * 32, "POST", "/sync/exchange", b"{}")
        for _ in range(10):
            self.check("192.168.9.9", bad)
        good = S.sign_request("lap123456", self.sec, "POST", "/sync/exchange", b"{}")
        self.assertEqual(self.check("192.168.9.9", good)[0], 429)

    def test_private_ranges(self):
        for ip in ("127.0.0.1", "::1", "10.1.2.3", "172.20.0.1", "192.168.0.9", "fe80::1", "::ffff:192.168.1.2"):
            self.assertTrue(S.is_private(ip), ip)
        for ip in ("8.8.8.8", "172.32.0.1", "100.64.0.1", "2001:4860::8888", "nonsense"):
            self.assertFalse(S.is_private(ip), ip)


class TestPairing(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {k: "" for k in _ENV_SECRETS})
        env.start()
        self.addCleanup(env.stop)
        self.hub, self.lap = Node("Desktop"), Node("Laptop")
        self.addCleanup(self.hub.tmp.cleanup)
        self.addCleanup(self.lap.tmp.cleanup)

    def test_shared_secret_matches_and_code_is_single_use(self):
        _pair_in_process(self.hub, self.lap)
        with self.lap:
            hub_id, hp = S._hub_peer()
            s_lap = S._get_secret(hub_id)
            self.assertEqual(S.load()["role"], "client")
            self.assertTrue(S.load()["enabled"])
        with self.hub:
            self.assertEqual(hub_id, self.hub.id)
            s_hub = S._get_secret(self.lap.id)
            self.assertEqual(S._peers()["peers"][self.lap.id]["role"], "client")
            self.assertIsNone(S._STATE["pair"])
        self.assertEqual(len(s_lap), 64)
        self.assertEqual(s_lap, s_hub)
        self.assertNotIn(s_lap, (self.hub.root / "sync_settings.json").read_text())

    def test_wrong_code_refused_then_closed(self):
        with self.hub:
            S.save({"enabled": True, "role": "hub"})
            code = S.open_pairing()["code"]
            bad = str((int(code) + 1) % 10 ** 6).zfill(6)
            a_hex = format(pow(S._G, 12345, S._P), "x")
            body = {"device_id": "laptop0001", "name": "x", "A": a_hex, "nonce": "n" * 20,
                    "proof": S._pair_proof(bad, "client", a_hex, "n" * 20, "laptop0001")}
            for _ in range(S.PAIR_TRIES):
                self.assertEqual(S.handle_pair("192.168.1.5", body)[0], 403)
            good = dict(body, proof=S._pair_proof(code, "client", a_hex, "n" * 20, "laptop0001"))
            st, out = S.handle_pair("192.168.1.5", good)
            self.assertEqual(st, 403)
            self.assertIn("No pairing code", out["error"])
            self.assertEqual(S.handle_pair("8.8.8.8", good)[0], 403)
            bad_key = dict(good, A="1")
            S.open_pairing()
            self.assertEqual(S.handle_pair("192.168.1.5", bad_key)[0], 400)

    def test_hub_address_must_be_private(self):
        with self.lap:
            self.assertEqual(S.normalize_hub("192.168.1.20"), "http://192.168.1.20:8766")
            self.assertEqual(S.normalize_hub("http://10.0.0.2:9000/"), "http://10.0.0.2:9000")
            for bad in ("8.8.8.8", "", "ftp://192.168.1.2", "http://u:p@192.168.1.2"):
                with self.assertRaises(ValueError):
                    S.normalize_hub(bad)


# ---------------------------------------------------------------------------
class TestStores(Pair):
    def test_settings_voice_local_and_secrets(self):
        with self.lap:
            B.save_settings({"companion_outfit": "kimono", "voice_fx": "helmet", "fish_voice": "abc123voice", "city": "Boston",
                             "mic_device": "Laptop Mic", "fish_api_key": "fishkey-SUPERSECRET-123"})
        self.sync()
        with self.hub:
            s = B.load_settings()
            self.assertEqual((s["companion_outfit"], s["voice_fx"], s["fish_voice"], s["city"]),
                             ("kimono", "helmet", "abc123voice", "Boston"))
            self.assertEqual(s["mic_device"], "")
            self.assertFalse(s["has_fish_api_key"])
            B.save_settings({"voice_pitch": 2})
        for _ in range(2):
            r = self.sync()
        self.assertEqual((r["sent"], r["received"], r["applied"]), (0, 0, 0))
        with self.lap:
            self.assertEqual(B.load_settings()["voice_pitch"], 2)
        with self.hub:
            with self.hub.conn() as c:
                dump = json.dumps([dict(r) for r in c.execute("SELECT * FROM sync_items")])
            self.assertNotIn("SUPERSECRET", dump)
        with self.lap, self.lap.conn() as c:
            self.assertNotIn("SUPERSECRET", json.dumps([dict(r) for r in c.execute("SELECT * FROM sync_items")]))

    def test_secret_hidden_inside_a_setting_stays_home(self):
        with self.lap:
            B.save_settings({"openai_api_key": "sk-proj-abcdefghijklmnop", "imap_user": "sk-proj-abcdefghijklmnop"})
        self.sync()
        with self.hub:
            self.assertEqual(B.load_settings()["imap_user"], "")

    def test_memories_both_ways_and_done_state(self):
        with self.lap, self.lap.conn() as c:
            je.add_memory(c, "Sebastian prefers short answers", category="preference")
        self.sync()
        with self.hub, self.hub.conn() as c:
            row = c.execute("SELECT id, status FROM jarvis_memory WHERE content LIKE 'Sebastian prefers%'").fetchone()
            self.assertEqual(row["status"], "active")
            je.update_memory_status(c, row["id"], "done")
        self.sync()
        with self.lap, self.lap.conn() as c:
            self.assertEqual(c.execute("SELECT status FROM jarvis_memory WHERE category = 'preference'").fetchone()[0], "done")

    def test_reminder_fires_once_and_state_syncs(self):
        due = time.time() + 60
        with self.lap, self.lap.conn() as c:
            import datetime as dt
            SCH.add_reminder(c, "submit ODE homework", dt.datetime.fromtimestamp(due))
        self.sync()
        with self.hub, self.hub.conn() as c:
            r = c.execute("SELECT * FROM companion_schedule WHERE kind = 'reminder'").fetchone()
            self.assertEqual((r["text"], r["status"]), ("submit ODE homework", "active"))
            self.assertAlmostEqual(r["due_ts"], due, places=3)
        # laptop was used just now, the desktop long ago: only the laptop rings
        now = time.time()
        with self.hub:
            S._update_peer(self.lap.id, last_seen=now, last_present=now)
            with mock.patch.dict(S._STATE, {"last_present": now - 7200}):
                self.assertFalse(S.fire_here(due, due + 5))
                self.assertTrue(S.fire_here(due, due + S.FIRE_GRACE + 5))  # nobody rang it: ring late here
        with self.lap:
            S._update_peer(self.hub.id, last_seen=now, last_present=now - 7200)
            with mock.patch.dict(S._STATE, {"last_present": now}):
                self.assertTrue(S.fire_here(due, due + 5))
        # the wrapped scheduler on the hub skips it; on the laptop it fires
        sch = SCH.Scheduler()
        with self.hub, self.hub.conn() as c, mock.patch.object(S, "fire_here", lambda d, n=None: False):
            wrapped = _wrap_fire(sch)
            row = dict(c.execute("SELECT * FROM companion_schedule").fetchone())
            with mock.patch.object(SCH, "publish") as pub:
                wrapped(c, row, due + 1)
            pub.assert_not_called()
            self.assertEqual(c.execute("SELECT status FROM companion_schedule").fetchone()[0], "active")
        with self.lap, self.lap.conn() as c, mock.patch.object(SCH, "publish"):
            row = dict(c.execute("SELECT * FROM companion_schedule").fetchone())
            sch._fire(c, row, due + 1)
            self.assertEqual(c.execute("SELECT status FROM companion_schedule").fetchone()[0], "fired")
        self.sync()
        with self.hub, self.hub.conn() as c:
            r = c.execute("SELECT status, fired_ts FROM companion_schedule").fetchone()
            self.assertEqual(r["status"], "fired")
            self.assertAlmostEqual(r["fired_ts"], due + 1, places=3)

    def test_notes_edit_conflict_and_delete(self):
        with self.lap, self.lap.conn() as c:
            je.save_vault_note(c, "Plasma/Debye length.md", "# Debye\nlambda_D")
        self.sync()
        p_hub = self.hub.root / "vault" / "Plasma" / "Debye length.md"
        self.assertEqual(p_hub.read_text(), "# Debye\nlambda_D")
        # both edit before the next sync: newest wins, the other PC keeps its version as a copy
        with self.hub, self.hub.conn() as c:
            je.save_vault_note(c, "Plasma/Debye length.md", "# Debye\nhub edit")
            S.refresh(c)
        time.sleep(0.01)
        with self.lap, self.lap.conn() as c:
            je.save_vault_note(c, "Plasma/Debye length.md", "# Debye\nlaptop edit")
        r = self.sync()
        self.assertEqual(r["conflicts"], 0)
        self.assertEqual(p_hub.read_text(), "# Debye\nlaptop edit")
        copies = [p.name for p in (self.hub.root / "vault" / "Plasma").iterdir() if "conflict" in p.name]
        self.assertEqual(len(copies), 1)
        self.assertEqual((self.hub.root / "vault" / "Plasma" / copies[0]).read_text(), "# Debye\nhub edit")
        self.sync()
        self.assertTrue((self.lap.root / "vault" / "Plasma" / copies[0]).is_file())
        # delete on the hub: the laptop's copy moves to sync_trash, not gone for good
        with self.hub, self.hub.conn() as c:
            doc = c.execute("SELECT id FROM vault_docs WHERE rel_path = 'Plasma/Debye length.md'").fetchone()
            je.delete_vault_note(c, doc[0])
        self.sync()
        self.assertFalse((self.lap.root / "vault" / "Plasma" / "Debye length.md").exists())
        trashed = list((self.lap.root / "sync_trash").rglob("Debye length.md"))
        self.assertEqual(len(trashed), 1)

    def test_me_note_rides_with_memories(self):
        import atelier_me
        for n in (self.hub, self.lap):
            with n, n.conn() as c:
                atelier_me.ensure_note(c)
                S.save({"kinds": {"notes": False}})
        with self.lap, self.lap.conn() as c:
            atelier_me.save(c, atelier_me.TEMPLATE + "- Plasma physics PhD is the goal\n")
        self.sync()
        vault = self.hub.root / "vault"
        self.assertIn("Plasma physics PhD", (vault / "Me.md").read_text())
        self.assertEqual([p.name for p in vault.iterdir() if "conflict" in p.name], [])  # a starter note isn't kept
        with self.hub:
            S.save({"kinds": {"memories": False}})
        with self.lap, self.lap.conn() as c:
            atelier_me.save(c, atelier_me.TEMPLATE + "- changed while memories were off on the hub\n")
        self.sync()
        self.assertNotIn("changed while", (vault / "Me.md").read_text())

    def test_offline_then_catch_up(self):
        with self.lap, self.lap.conn() as c:
            je.add_memory(c, "Exam week is in May", category="fact")
        with self.lap, mock.patch.object(S, "_signed_post", side_effect=RuntimeError("no route to host")):
            r = S.sync_now()
        self.assertFalse(r["ok"])
        self.assertIn("catch up", r["msg"])
        with self.lap, self.lap.conn() as c:
            je.add_memory(c, "Orgo lab on Thursday", category="fact")
        self.sync()
        with self.hub, self.hub.conn() as c:
            got = {r[0] for r in c.execute("SELECT content FROM jarvis_memory")}
        self.assertTrue({"Exam week is in May", "Orgo lab on Thursday"} <= got)

    def test_library_courses_cards_reviews_trail(self):
        import atelier_courses
        import atelier_fsrs
        import atelier_reader
        import atelier_study
        with self.lap, self.lap.conn() as c:
            pid = db.upsert_paper(c, {"title": "Introduction to Plasma Physics", "arxiv_id": "", "authors": ["F. Chen"],
                                      "domain": "Plasma", "abstract": "A classic."})
            db.update_paper_user_fields(c, pid, reading_status="reading", rating=5, notes="ch. 4 waves", tags=["plasma"])
            atelier_courses.ensure(c)
            cid = atelier_courses.add_course(c, "Physics II", code="PHY 216")["id"]
            atelier_courses.set_exam(c, cid, "2027-05-12")
            atelier_courses.add_work(c, cid, pid, chapters="Ch. 4")
            atelier_study.ensure(c)
            atelier_fsrs.ensure(c)
            c.execute("INSERT INTO study_cards (kind, front, back, paper_id, page, due, created_at) VALUES "
                      "('missed', 'Debye length?', 'sqrt(eps0 kT / n e^2)', ?, 12, '2026-12-20', '2026-12-01T00:00:00+00:00')", (pid,))
            card = c.execute("SELECT id FROM study_cards").fetchone()[0]
            c.execute("INSERT INTO study_review_log (card_id, ts, day, rating, elapsed_days, interval, state) VALUES "
                      "(?, '2026-12-10T10:00:00+00:00', '2026-12-10', 3, 2, 4, 'review')", (card,))
            atelier_reader.ensure(c)
            c.execute("INSERT INTO reading_trail (ts, day, paper_id, page, first_page, seconds) VALUES "
                      "('2026-12-11T09:00:00', '2026-12-11', ?, 40, 30, 600)", (pid,))
            c.commit()
        self.sync()
        with self.hub, self.hub.conn() as c:
            p = c.execute("SELECT * FROM papers WHERE title = 'Introduction to Plasma Physics'").fetchone()
            self.assertEqual((p["reading_status"], p["rating"], p["notes"], p["pdf_downloaded"]), ("reading", 5, "ch. 4 waves", 0))
            self.assertEqual(db.get_paper(c, p["id"])["tags"], ["plasma"])
            sh = c.execute("SELECT * FROM course_shelves WHERE slug = 'physics-ii'").fetchone()
            self.assertEqual(sh["exam_date"], "2027-05-12")
            self.assertEqual(c.execute("SELECT paper_id FROM course_works WHERE course_id = ?", (sh["id"],)).fetchone()[0], p["id"])
            cd = c.execute("SELECT * FROM study_cards").fetchone()
            self.assertEqual((cd["front"], cd["paper_id"]), ("Debye length?", p["id"]))
            self.assertEqual(c.execute("SELECT card_id, rating FROM study_review_log").fetchone()[:], (cd["id"], 3))
            self.assertEqual(c.execute("SELECT paper_id, seconds FROM reading_trail").fetchone()[:], (p["id"], 600))
            # exam date moved on the desktop travels back
            atelier_courses.set_exam(c, "physics-ii", "2027-05-14")
        self.sync()
        for _ in range(2):  # settled: nothing bounces back and forth
            r = self.sync()
        self.assertEqual((r["sent"], r["received"], r["applied"]), (0, 0, 0))
        with self.lap, self.lap.conn() as c:
            self.assertEqual(c.execute("SELECT exam_date FROM course_shelves WHERE slug = 'physics-ii'").fetchone()[0], "2027-05-14")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM study_review_log").fetchone()[0], 1)  # no echo duplicates
            self.assertEqual(c.execute("SELECT COUNT(*) FROM reading_trail").fetchone()[0], 1)

    def test_kind_toggle_off_skips(self):
        with self.lap:
            S.save({"kinds": {"notes": False}})
        with self.lap, self.lap.conn() as c:
            je.save_vault_note(c, "private.md", "laptop only")
        self.sync()
        self.assertFalse((self.hub.root / "vault" / "private.md").exists())

    def test_hub_turning_a_kind_back_on_gets_everything(self):
        with self.hub:
            S.save({"kinds": {"notes": False}})
        with self.lap, self.lap.conn() as c:
            je.save_vault_note(c, "later.md", "made while the hub skipped notes")
        self.sync()
        self.assertFalse((self.hub.root / "vault" / "later.md").exists())
        with self.hub:
            S.save({"kinds": {"notes": True}})
        self.sync()
        self.sync()
        self.assertEqual((self.hub.root / "vault" / "later.md").read_text(), "made while the hub skipped notes")

    def test_course_work_without_its_paper_does_not_bounce(self):
        import atelier_courses
        for n in (self.hub, self.lap):
            with n:
                S.save({"kinds": {"library": False}})
        with self.lap, self.lap.conn() as c:
            pid = db.upsert_paper(c, {"title": "Griffiths Electrodynamics", "authors": ["D. Griffiths"]})
            atelier_courses.ensure(c)
            cid = atelier_courses.add_course(c, "EM", code="PHY 2")["id"]
            atelier_courses.add_work(c, cid, pid)
        for _ in range(3):
            r = self.sync()
        self.assertEqual((r["sent"], r["applied"]), (0, 0))
        with self.hub, self.hub.conn() as c:
            self.assertEqual(c.execute("SELECT code FROM course_shelves WHERE slug = 'em'").fetchone()[0], "PHY 2")

    def test_status_shows_versions_and_models(self):
        self.sync()
        with self.lap:
            st = S.status()
        self.assertEqual(st["role"], "client")
        hub = next(p for p in st["peers"] if p["role"] == "hub")
        self.assertEqual(hub["name"], "Desktop")
        self.assertTrue(hub["version"])
        self.assertIn("model", hub)
        self.assertEqual(st["version_drift"], [])
        with self.hub:
            st = S.status()
        lap = next(p for p in st["peers"] if p["device_id"] == self.lap.id)
        self.assertEqual(lap["name"], "Laptop")
        self.assertNotIn("secret", json.dumps(st))


class TestInstall(unittest.TestCase):
    def test_install_wraps_the_live_scheduler_once(self):
        sch = SCH.Scheduler()
        calls = []
        sch._fire = lambda conn, r, now: calls.append(r["id"])
        with mock.patch.object(SCH, "scheduler", sch), mock.patch.object(S, "_loop", lambda: None), \
                mock.patch.dict(S._STATE, {"installed": False}), mock.patch.object(SCH.hub, "listen") as lis, \
                mock.patch.object(S, "fire_here", side_effect=lambda d, n=None: d < 100):
            S.install()
            S.install()
            lis.assert_called_once()
            sch._fire(None, {"id": 1, "kind": "reminder", "due_ts": 50}, 60)
            sch._fire(None, {"id": 2, "kind": "reminder", "due_ts": 500}, 600)
            sch._fire(None, {"id": 3, "kind": "timer", "due_ts": 500}, 600)
        self.assertEqual(calls, [1, 3])  # timers are per PC and always ring


def _wrap_fire(sch):
    """The same wrapper install() puts on the live scheduler."""
    orig = sch._fire

    def _fire(conn, r, now):
        if r.get("kind") == "reminder" and not S.fire_here(float(r.get("due_ts") or 0), now):
            return
        return orig(conn, r, now)
    return _fire


# ---------------------------------------------------------------------------
# Two real servers (temp data dirs) on 8834 / 8835: hub and laptop, paired over HTTP.
# ---------------------------------------------------------------------------
_LAUNCH = r'''
import sys, pathlib
root = pathlib.Path(sys.argv[1]); port = sys.argv[2]
sys.path.insert(0, sys.argv[3])
import db
db.ROOT_DIR = root; db.DB_PATH = root / "papers_db.sqlite"; db.VAULT_DIR = root / "vault"
db.PAPERS_DIR = root / "papers"; db.PORTFOLIO_PATH = root / "portfolio.json"
_real = db.get_connection
db.get_connection = lambda p=None, *a, **k: _real(p or db.DB_PATH)
db.init_db.__defaults__ = (db.DB_PATH,)
import atelier_brain, atelier_hub, atelier_scheduler, atelier_sync
atelier_brain._keyring = lambda: None
atelier_sync._keyring = lambda: None
atelier_hub.tick = lambda: None
atelier_scheduler.Scheduler._daily = lambda self, conn: None
atelier_scheduler.Scheduler._maybe_checkin = lambda self, now: None
try:
    import atelier_wakebrain; atelier_wakebrain.ensure_brain_async = lambda *a, **k: None
except Exception:
    pass
try:
    import atelier_push; atelier_push.attach = lambda *a, **k: None
except Exception:
    pass
import server
server.start_background_sync = lambda **k: None
sys.argv = ["server.py", "--port", port]
server.main()
'''


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _req(port: int, method: str, path: str, body=None, timeout: float = 30):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                               headers={"Content-Type": "application/json"} if data else {})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with op.open(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


@unittest.skipIf(os.environ.get("ATELIER_SKIP_SERVER_TESTS") == "1", "server tests off")
class TestTwoServers(unittest.TestCase):
    HUB, LAP = 8834, 8835

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        launch = base / "launch.py"
        launch.write_text(_LAUNCH, encoding="utf-8")
        self.sync_port = _free_port()
        env = {k: v for k, v in os.environ.items() if k not in _ENV_SECRETS}
        env.update(NO_PROXY="*", no_proxy="*", HTTP_PROXY="", HTTPS_PROXY="", http_proxy="", https_proxy="")
        self.procs = []
        self.roots = {}
        for name, port in (("hub", self.HUB), ("lap", self.LAP)):
            root = base / name
            root.mkdir()
            (root / "companion_settings.json").write_text(json.dumps({"brain_provider": "offline", "arxiv_watch": False,
                                                                       "morning_brief": False, "evening_nudge": False,
                                                                       "daily_backup": False, "checkin_enabled": False}))
            self.roots[name] = root
            log = open(base / f"{name}.log", "w")
            self.addCleanup(log.close)
            p = subprocess.Popen([sys.executable, str(launch), str(root), str(port), str(ROOT)], cwd=str(base), env=env,
                                 stdout=log, stderr=subprocess.STDOUT)
            self.procs.append(p)
            self.addCleanup(self._kill, p)
        for port in (self.HUB, self.LAP):
            self._wait(port)

    @staticmethod
    def _kill(p):
        p.terminate()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()

    def _wait(self, port):
        end = time.time() + 40
        while time.time() < end:
            try:
                if _req(port, "GET", "/api/sync/status", timeout=3)[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.3)
        logs = "\n".join((Path(self.tmp.name) / f"{n}.log").read_text()[-2000:] for n in ("hub", "lap"))
        self.fail(f"server on {port} didn't start\n{logs}")

    def test_pair_and_sync_reminder_note_setting_not_secret(self):
        H, L = self.HUB, self.LAP
        st, s = _req(H, "POST", "/api/sync/settings", {"enabled": True, "role": "hub", "device_name": "Desktop", "port": self.sync_port})
        self.assertEqual(st, 200, s)
        self.assertEqual(s["listening"], str(self.sync_port))
        _req(L, "POST", "/api/sync/settings", {"device_name": "Laptop", "role": "client"})
        st, code = _req(H, "POST", "/api/sync/pair/open", {})
        self.assertEqual(st, 200, code)
        self.assertEqual(_req(L, "POST", "/api/sync/pair", {"hub": f"127.0.0.1:{self.sync_port}", "code": "000000" if code["code"] != "000000" else "111111"})[0], 400)
        st, code = _req(H, "POST", "/api/sync/pair/open", {})
        st, pr = _req(L, "POST", "/api/sync/pair", {"hub": f"127.0.0.1:{self.sync_port}", "code": code["code"]})
        self.assertEqual(st, 200, pr)

        # laptop: a reminder, a note, a setting and a secret
        st, r = _req(L, "POST", "/api/companion/reminders", {"text": "office hours with Prof. Ardebili", "when": "tomorrow at 3pm"})
        self.assertEqual(st, 201, r)
        self.assertEqual(_req(L, "PUT", "/api/vault/note", {"rel_path": "Fusion/Tokamak notes.md", "content": "# Tokamak\nq > 1"})[0], 200)
        st, s = _req(L, "POST", "/api/companion/settings", {"companion_outfit": "trench", "fish_api_key": "fish-NEVER-LEAVES-7788"})
        self.assertEqual(st, 200, s)
        self.assertTrue(s["has_fish_api_key"])
        # desktop: a setting change of its own
        self.assertEqual(_req(H, "POST", "/api/companion/settings", {"city": "Queens"})[0], 200)

        st, res = _req(L, "POST", "/api/sync/now", {})
        self.assertTrue(res["ok"], res)
        self.assertGreater(res["sent"], 0)

        hub_s = _req(H, "GET", "/api/companion/settings")[1]
        self.assertEqual(hub_s["companion_outfit"], "trench")
        self.assertFalse(hub_s["has_fish_api_key"])
        self.assertEqual(_req(L, "GET", "/api/companion/settings")[1]["city"], "Queens")
        self.assertEqual((self.roots["hub"] / "vault" / "Fusion" / "Tokamak notes.md").read_text(), "# Tokamak\nq > 1")
        sched = _req(H, "GET", "/api/companion/schedule")[1]
        self.assertIn("office hours with Prof. Ardebili", json.dumps(sched))
        for f in self.roots["hub"].rglob("*"):
            if f.is_file():
                self.assertNotIn(b"NEVER-LEAVES", f.read_bytes(), f)

        st, stat = _req(L, "GET", "/api/sync/status")
        hub = next(p for p in stat["peers"] if p["role"] == "hub")
        self.assertEqual((hub["name"], hub["version"]), ("Desktop", stat["device"]["version"]))
        self.assertTrue(hub["model"])
        st, stat = _req(H, "GET", "/api/sync/status")
        self.assertEqual(stat["peers"][0]["name"], "Laptop")

        # the sync port answers only /sync/*; an unsigned exchange is refused
        st, out = _req(self.sync_port, "POST", "/sync/exchange", {"items": []})
        self.assertEqual(st, 401)
        self.assertEqual(_req(self.sync_port, "GET", "/api/companion/settings")[0], 404)
