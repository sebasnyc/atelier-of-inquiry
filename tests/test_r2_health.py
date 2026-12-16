"""r2-health: scrubber, privacy + local-only guard, Doctor, safe start, offline memory, About me, report card,
setup wizard state, and the bug fixes (vitals, weather, vault keys, update settings GET, installer deps)."""

import datetime as dt
import json
import logging
import os
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import atelier_doctor as D
import atelier_hub
import atelier_health_api as H
import atelier_me as ME
import atelier_memory as M
import atelier_privacy as P
import atelier_report as R
import atelier_safestart as SS
import atelier_secrets as S
import atelier_setup as SU
import db
import jarvis_engine as je


class TmpRoot(unittest.TestCase):
    """A throwaway ROOT_DIR / DB / vault so nothing touches the real install."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.dbp = self.root / "papers_db.sqlite"
        db.init_db(self.dbp)
        self.conn = db.get_connection(self.dbp)
        self.addCleanup(self.conn.close)
        real = db.get_connection
        vault = self.root / "vault"
        pats = [
            mock.patch.object(db, "ROOT_DIR", self.root), mock.patch.object(db, "DB_PATH", self.dbp),
            mock.patch.object(db, "VAULT_DIR", vault), mock.patch.object(je, "VAULT_DIR", vault),
            mock.patch.object(db, "get_connection", lambda *a, **k: real(a[0] if a else self.dbp)),
            mock.patch.object(P, "PATH", self.root / "privacy.json"), mock.patch.object(SS, "PATH", self.root / "safe_start.json"),
            mock.patch.object(SS, "SNAP_DIR", self.root / "versions"), mock.patch.object(SU, "PATH", self.root / "setup_state.json"),
            mock.patch.object(D, "LOG_DIR", self.root / "logs"),
            mock.patch.object(atelier_hub, "SETTINGS_PATH", self.root / "hub_settings.json"),
            mock.patch.object(S, "_KNOWN", {"vals": [], "at": 1e18, "names": []}),
        ]
        for p in pats:
            p.start()
            self.addCleanup(p.stop)
        P._CACHE["mtime"] = None
        self.addCleanup(lambda: P._CACHE.update(mtime=None))
        ME._CACHE["mtime"] = None


# ---------------------------------------------------------------------------
class TestSecrets(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(S, "_KNOWN", {"vals": [], "at": 1e18, "names": ["Sebastian"]})
        p.start()
        self.addCleanup(p.stop)

    def test_keys_and_values(self):
        cases = {
            "key sk-or-v1-abcdef0123456789abcdef0123": "<key>",
            "Authorization: Bearer abcdefghijklmnop": "<redacted>",
            "password=hunter22": "password=<redacted>",
            "https://bob:pw123@host.example/x": "<user>:<redacted>@",
            "https://x.test/a?api_key=abc123&x=1": "api_key=<redacted>",
            "ghp_" + "a" * 36: "<key>",
            "mysql -u root -pS3cret db": "-p<redacted>",
            "C:\\Users\\Sebastian\\AppData": "C:\\Users\\<user>",
            "mail sebastian@example.com now": "<email>",
            "https://calendar.google.com/calendar/ical/x/private-abc123def456/basic.ics": "private-<redacted>",
        }
        for raw, want in cases.items():
            self.assertIn(want, S.scrub(raw), raw)

    def test_keeps_readable_text(self):
        for t in ("max_tokens=4096", "the secret: test first", "docker run -p 8080:80 img", "commit 0123456789abcdef0123456789abcdef01234567",
                  "Calc III midterm is March 12"):
            self.assertEqual(S.scrub(t), t)

    def test_registered_secret_and_names(self):
        S.register_secret("zz-my-fish-key-zz")
        out, counts = S.scrub_report("fish zz-my-fish-key-zz for Sebastian", names=True)
        self.assertNotIn("zz-my-fish-key-zz", out)
        self.assertNotIn("Sebastian", out)
        self.assertEqual(counts.get("NAMES"), 1)
        self.assertEqual(S.scrub_obj({"a": ["password=abcdefgh1"]}), {"a": ["password=<redacted>"]})

    def test_long_input_is_fast(self):
        import time

        t = time.time()
        S.scrub("a" * 200000 + "password=" + "b" * 50000)
        self.assertLess(time.time() - t, 3)

    def test_caption_guard_and_logging(self):
        class Hub:
            def __init__(self):
                self.got = []

            def publish(self, ev):
                self.got.append(ev)
                return ev

        h = Hub()
        self.assertTrue(S.guard_captions(h))
        self.assertFalse(S.guard_captions(h))
        h.publish({"text": "token: abcdefgh12345"})
        self.assertEqual(h.got[0]["text"], "token: <redacted>")
        rec = logging.LogRecord("x", logging.INFO, "f", 1, "key=%s", ("sk-ant-" + "b" * 30,), None)
        S.ScrubFilter().filter(rec)
        self.assertNotIn("bbbbbbbb", rec.getMessage())


# ---------------------------------------------------------------------------
class TestPrivacy(TmpRoot):
    def test_local_hosts(self):
        for h in ("127.0.0.1", "localhost", "::1", "192.168.1.20", "10.0.0.5", "desktop", "pc.local"):
            self.assertTrue(P.is_local_host(h), h)
        for h in ("api.fish.audio", "openrouter.ai", "8.8.8.8"):
            self.assertFalse(P.is_local_host(h), h)
        self.assertEqual(P.service_for("api.fish.audio"), "fish")
        self.assertEqual(P.service_for("export.arxiv.org"), "arxiv")
        self.assertEqual(P.service_for("geocoding-api.open-meteo.com"), "weather")

    def test_switch_blocks_and_counts(self):
        P.BLOCKED.clear()
        P.check("openrouter.ai", 443)  # off: allowed, counted
        P.set_local_only(True)
        self.addCleanup(lambda: P._sync_git_env(False))
        self.assertTrue(P.local_only())
        self.assertEqual(os.environ.get("GIT_ALLOW_PROTOCOL"), "file")
        with self.assertRaises(P.LocalOnlyBlocked):
            P.check("api.fish.audio", 443)
        P.check("127.0.0.1", 11434)
        self.assertEqual(P.BLOCKED.get("fish"), 1)
        P.set_local_only(False)
        self.assertNotIn("GIT_ALLOW_PROTOCOL", os.environ)

    def test_guard_on_socket(self):
        installed = P.install_guard()
        if installed:
            self.addCleanup(P.uninstall_guard)
        P.set_local_only(True)
        self.addCleanup(lambda: P._sync_git_env(False))
        with self.assertRaises(OSError) as cm:
            socket.create_connection(("api.fish.audio", 443), timeout=0.5)
        self.assertIsInstance(cm.exception, P.LocalOnlyBlocked)
        with self.assertRaises(urllib.error.URLError) as cm2:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open("https://openrouter.ai/api/v1/models", timeout=1)
        self.assertIn("Local-only", str(cm2.exception))
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with self.assertRaises(ConnectionRefusedError):  # loopback goes through to a real (closed) port
            socket.create_connection(("127.0.0.1", port), timeout=0.5)

    def test_services_follow_settings(self):
        rows = {r["id"]: r for r in P.services({"brain_provider": "openrouter", "voice_provider": "fish", "ears_provider": "builtin",
                                                 "local_base_url": "http://127.0.0.1:11434/v1", "arxiv_watch": False})}
        self.assertTrue(rows["openrouter"]["on"])
        self.assertTrue(rows["fish"]["on"])
        self.assertFalse(rows["groq"]["on"])
        self.assertFalse(rows["arxiv"]["on"])
        self.assertFalse(rows["local_net"]["on"])
        for k in ("fish", "openrouter", "weather", "arxiv"):
            self.assertIn(k, rows)

    def test_export_and_delete(self):
        sid = je.ensure_session(self.conn, None, "t")
        je.append_message(self.conn, sid, "user", "hello there")
        je.add_memory(self.conn, "The user likes tea")
        (self.root / "companion_settings.json").write_text(json.dumps({"user_name": "S", "fish_api_key": "nope"}))
        (self.root / "vault").mkdir()
        (self.root / "vault" / "a.md").write_text("# A")
        out = P.export_all()
        with zipfile.ZipFile(out["path"]) as z:
            names = z.namelist()
            self.assertIn("papers_db.sqlite", names)
            self.assertIn("vault/a.md", names)
            st = json.loads(z.read("settings/companion_settings.json"))
        self.assertNotIn("fish_api_key", st)
        with self.assertRaises(ValueError):
            P.delete_all("yes please", conn=self.conn)
        with mock.patch("atelier_backup.backup", return_value={"path": "b.sqlite"}):
            res = P.delete_all("delete my data", conn=self.conn)
        self.assertEqual(res["backup"], "b.sqlite")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM jarvis_messages").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM jarvis_memory").fetchone()[0], 0)
        self.assertTrue((self.root / "vault" / "a.md").is_file())  # notes kept unless asked


# ---------------------------------------------------------------------------
class TestDoctor(TmpRoot):
    def test_parsers_and_fit(self):
        g = D.parse_nvidia_gpu("NVIDIA GeForce RTX 5060 Laptop GPU, 6900, 8188, 37\n")
        self.assertEqual(g["name"], "NVIDIA GeForce RTX 5060 Laptop GPU")
        self.assertAlmostEqual(g["total_gb"], 8.0, places=1)
        apps = D.parse_nvidia_apps("100, C:\\Games\\Overwatch.exe, 3000\n200, ollama.exe, 4800\n")
        self.assertEqual(apps[0]["name"], "ollama.exe")
        self.assertIsNone(D.parse_nvidia_gpu("garbage"))
        mi = {"general.architecture": "qwen2", "qwen2.block_count": 28, "qwen2.embedding_length": 3584,
              "qwen2.attention.head_count": 28, "qwen2.attention.head_count_kv": 4, "qwen2.context_length": 32768}
        kv = D.kv_bytes(mi, 8192)
        self.assertEqual(kv, 2 * 28 * 8192 * 4 * 128 * 2)
        self.assertEqual(D.context_length(mi), 32768)
        GB = D.GB
        self.assertEqual(D.fit_light(int(4.7 * GB), kv, 8.0, 16)[0], "green")
        self.assertEqual(D.fit_light(int(9 * GB), kv, 8.0, 16)[0], "yellow")
        self.assertEqual(D.fit_light(int(40 * GB), kv, 8.0, 8)[0], "red")
        self.assertEqual(D.fit_light(GB, 0, None)[0], "unknown")

    def test_slow_reasons(self):
        f = {"brain": {"online": True, "provider": "local"},
             "ps": [{"name": "qwen2.5:7b", "size": 100, "size_vram": 60, "gpu_pct": 60}],
             "gpu": {"used_gb": 7.8, "total_gb": 8.0, "apps": [{"name": "Overwatch.exe", "used_gb": 3.1}]},
             "sys": {"cpu_pct": 97, "top_proc": {"name": "chrome.exe"}, "ram_pct": 95}}
        rs = D.slow_reasons(f)
        text = " ".join(r["problem"] + r["fix"] for r in rs)
        for want in ("60%", "Overwatch.exe", "chrome.exe", "memory is almost full"):
            self.assertIn(want, text)
        self.assertTrue(all(r["fix"] for r in rs))
        cold = D.slow_reasons({"brain": {"online": True, "provider": "local"}, "ps": [], "gpu": None, "sys": {}})
        self.assertIn("isn't loaded", cold[0]["problem"])
        self.assertEqual(D.slow_reasons({"brain": {"online": True, "provider": "local"}, "ps": [{"name": "m", "size": 10, "size_vram": 10, "gpu_pct": 100}],
                                         "gpu": {"used_gb": 5, "total_gb": 8}, "sys": {"cpu_pct": 10, "ram_pct": 40}}), [])
        self.assertIn("Nothing on your PC", D.slow_none({"provider": "local"}))
        off = D.slow_reasons({"brain": {"online": False, "provider": "local", "detail": "Start Ollama"}, "ps": None})
        self.assertIn("isn't answering", off[0]["problem"])

    def test_crash_log_scrubbed(self):
        try:
            raise RuntimeError("boom with password=hunter2222 and sk-or-v1-" + "a" * 30)
        except RuntimeError as e:
            p = D.write_crash(e, "startup")
        txt = p.read_text()
        self.assertIn("RuntimeError", txt)
        self.assertNotIn("hunter2222", txt)
        self.assertNotIn("aaaaaaaaaaaa", txt)
        D.log_error("thread x: token=abcdefgh1234 failed")
        errs = D.recent_errors()
        self.assertEqual(len(errs["crashes"]), 1)
        self.assertIn("<redacted>", errs["errors"][0])

    def test_never_raises_when_dir_unwritable(self):
        self.assertIsNone(D.write_crash(RuntimeError("x"), log_dir=Path("/proc/nope/never")))

    def test_summary_redacted(self):
        rep = {"version": "1.6.1", "rows": [{"id": "brain", "name": "Brain", "state": "check", "detail": "key sk-or-v1-" + "c" * 30 + " rejected",
                                            "fix": "Check the key"}, {"id": "mic", "name": "Microphone", "state": "check", "detail": "x", "fix": ""}],
               "slow": {"reasons": [{"problem": "GPU full", "fix": "close"}]},
               "errors": {"crashes": [{"at": "2026-12-15T10:00", "error": "OSError: C:\\Users\\Sebastian\\x"}], "errors": []}}
        out = D.summary(rep)
        self.assertNotIn("cccccccc", out["text"])
        self.assertNotIn("Sebastian", out["text"])
        self.assertNotIn("Microphone", out["text"])
        self.assertIn("CHATS", out["left_out"])
        self.assertIn("KEYS", out["left_out"])
        self.assertLessEqual(len(out["text"].splitlines()), 12)

    def test_checks_offline_machine(self):
        with mock.patch.object(D, "_brain_status", return_value={"online": False, "provider": "local", "detail": "No local model server answered"}), \
             mock.patch.object(D, "ollama_tags", return_value=None), mock.patch.object(D, "gpu", return_value=None), \
             mock.patch.object(D, "_port_open", return_value=False), \
             mock.patch("atelier_voice.voice_status", return_value={"voice": "SYSTEM", "voice_ready": True, "ears": "WHISPER", "ears_ready": False}):
            rows = {r["id"]: r for r in D.checks(port=8765)}
        self.assertEqual(rows["brain"]["state"], "check")
        self.assertIn("Install Ollama", rows["ollama"]["fix"])
        self.assertEqual(rows["gpu"]["state"], "off")
        self.assertEqual(rows["ports"]["state"], "ok")
        self.assertIn("ollama_port", rows)
        self.assertEqual(rows["ears"]["state"], "check")
        self.assertIn("packages", rows)


# ---------------------------------------------------------------------------
class TestSafeStart(TmpRoot):
    def cur(self, v, c="abc1234"):
        return mock.patch.object(SS, "current", return_value={"id": f"{v}+{c}", "version": v, "commit": c})

    def test_failed_starts_offer_rollback(self):
        with self.cur("1.6.1", "aaa1111"), mock.patch.object(SS, "install_kind", return_value="git"):
            SS.begin()
            SS.mark_good()
        with self.cur("1.7.0", "bbb2222"), mock.patch.object(SS, "install_kind", return_value="git"):
            SS.begin()  # crashes hard: never marked good
            self.assertEqual(SS.status()["fails"], 0)
            SS.begin()  # previous attempt counted
            self.assertEqual(SS.status()["fails"], 1)
            self.assertFalse(SS.status()["offer_rollback"])
            SS.failed("startup")
            st = SS.status()
            self.assertTrue(st["offer_rollback"])
            self.assertIn("1.6.1", st["message"])
            calls = []
            r = SS.rollback(runner=lambda a: calls.append(a) or mock.Mock(returncode=0, stderr=""))
            self.assertTrue(r["ok"])
            self.assertEqual(calls, [["reset", "--keep", "aaa1111"]])
            self.assertTrue(SS.updates_on_hold())
            SS.release_hold()
            self.assertFalse(SS.updates_on_hold())

    def test_git_refusal_changes_nothing(self):
        with self.cur("1.6.1", "aaa1111"), mock.patch.object(SS, "install_kind", return_value="git"):
            SS.mark_good()
        with self.cur("1.7.0", "bbb2222"), mock.patch.object(SS, "install_kind", return_value="git"):
            r = SS.rollback(runner=lambda a: mock.Mock(returncode=1, stderr="local changes"))
        self.assertFalse(r["ok"])
        self.assertFalse(SS.updates_on_hold())

    def test_zip_snapshot_rollback(self):
        (self.root / "app.py").write_text("v1")
        (self.root / "static").mkdir()
        (self.root / "static" / "x.js").write_text("v1js")
        (self.root / "companion_settings.json").write_text("{}")
        with self.cur("1.6.1", ""), mock.patch.object(SS, "install_kind", return_value="zip"), mock.patch.object(SS, "_root", return_value=self.root):
            SS.mark_good()
        snap = next((self.root / "versions").iterdir())
        self.assertTrue((snap / "static" / "x.js").is_file())
        self.assertFalse((snap / "companion_settings.json").exists())
        (self.root / "app.py").write_text("v2 broken")
        with self.cur("1.7.0", ""), mock.patch.object(SS, "install_kind", return_value="zip"), mock.patch.object(SS, "_root", return_value=self.root):
            r = SS.rollback()
        self.assertTrue(r["ok"])
        self.assertEqual((self.root / "app.py").read_text(), "v1")

    def test_frozen_and_clean_exit(self):
        with self.cur("1.6.1"):
            SS.mark_good()
        with self.cur("1.7.0"), mock.patch.object(SS, "install_kind", return_value="frozen"):
            r = SS.rollback()
            self.assertFalse(r["ok"])
            self.assertTrue(r["manual"])
            SS.begin()
            SS.clean_exit()
            SS.begin()
            self.assertEqual(SS.status()["fails"], 0)

    def test_git_commit_reader(self):
        g = self.root / ".git"
        (g / "refs" / "heads").mkdir(parents=True)
        (g / "HEAD").write_text("ref: refs/heads/main\n")
        (g / "refs" / "heads" / "main").write_text("0123456789abcdef0123456789abcdef01234567\n")
        self.assertEqual(SS.git_commit(self.root), "0123456789abcdef0123456789abcdef01234567")


# ---------------------------------------------------------------------------
class FakeBrain:
    def __init__(self, online):
        self.online = online

    def brain_status(self):
        return {"online": self.online}

    def complete(self, msgs, max_tokens=400):
        return json.dumps({"summary": "Talked about the tokamak lab.", "facts": []})


class TestOfflineMemory(TmpRoot):
    TODAY = dt.date(2026, 12, 15)

    def test_parse(self):
        p = M.parse_remember("my Calc III midterm is March 12", self.TODAY)
        self.assertEqual(p["due_at"], "2027-03-12")
        self.assertTrue(p["content"].startswith("The user's Calc III midterm"))
        self.assertEqual(M.parse_remember("the ODE quiz is 3/14 at 10am", self.TODAY)["due_at"], "2027-03-14T10:00")
        self.assertEqual(M.parse_remember("lab report due next Friday", self.TODAY)["date"], "2026-12-18")
        self.assertEqual(M.parse_remember("exam tomorrow", self.TODAY)["date"], "2026-12-16")
        self.assertEqual(M.parse_remember("trip on 12 June 2027", self.TODAY)["date"], "2027-06-12")
        self.assertEqual(M.parse_remember("thing in 2 weeks", self.TODAY)["date"], "2026-12-29")
        self.assertEqual(M.parse_remember("I prefer SI units", self.TODAY), {"content": "The user prefers SI units", "category": "preference",
                                                                            "due_at": "", "date": ""})
        self.assertEqual(M.parse_remember("feb 30", self.TODAY)["date"], "")

    def test_remember_saves_dated_fact_and_refuses_secrets(self):
        item = M.remember(self.conn, "my Calc III midterm is March 12", self.TODAY)
        self.assertEqual(item["due_at"], "2027-03-12")
        again = M.remember(self.conn, "my Calc III midterm is March 12", self.TODAY)
        self.assertTrue(again["duplicate"])
        with self.assertRaises(ValueError):
            M.remember(self.conn, "my bank pin is 4321", self.TODAY)
        up = M.upcoming(self.conn, days=120, today=self.TODAY)
        self.assertEqual(up[0]["date"], "2027-03-12")

    def test_companion_skill_uses_parser(self):
        import atelier_companion as ac

        out = ac.sk_remember(self.conn, "", "", mock.Mock(group=lambda k: "my ODE exam is on 2027-05-04"))
        self.assertIn("ODE exam", out["reply"])
        self.assertEqual(je.list_memory(self.conn)[0]["due_at"], "2027-05-04")

    def test_queue_when_brain_offline(self):
        sid = je.ensure_session(self.conn, None, "t")
        for u in ("I'm writing up the tokamak confinement lab tonight", "Use SI units for everything please"):
            je.append_message(self.conn, sid, "user", u)
            je.append_message(self.conn, sid, "assistant", "ok")
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=60)).replace(microsecond=0).isoformat()
        self.conn.execute("UPDATE jarvis_messages SET created_at = ?", (old,))
        self.conn.commit()
        M._TRIED.clear()
        self.assertEqual(M.quiet_sessions(self.conn), [])  # past the 48 h horizon: would be lost
        M.enqueue(self.conn, [sid])
        self.assertEqual(M.queue_count(self.conn), 1)
        self.assertEqual(M.quiet_sessions(self.conn), [sid])
        with mock.patch.object(M, "_brain", lambda: FakeBrain(False)):
            self.assertEqual(M.quiet_job(publish=lambda *a, **k: None), [])
        self.assertEqual(M.queue_count(self.conn), 1)
        got = []
        with mock.patch.object(M, "_brain", lambda: FakeBrain(True)), mock.patch.object(M, "_embedder", lambda c: None):
            M.quiet_job(publish=lambda *a, **k: got.append(k))
        self.assertEqual(M.queue_count(self.conn), 0)
        self.assertEqual(len(got), 1)

    def test_offline_brain_enqueues_quiet_sessions(self):
        with mock.patch.object(M, "quiet_sessions", return_value=[7, 8]), mock.patch.object(M, "_brain", lambda: FakeBrain(False)):
            M.quiet_job(publish=lambda *a, **k: None)
        self.assertEqual(sorted(M.queued(self.conn)), [7, 8])


# ---------------------------------------------------------------------------
class TestAboutMe(TmpRoot):
    def test_week_of_questions_and_approval(self):
        d0 = dt.date(2026, 12, 1)
        ME.ensure(self.conn)
        q = ME.due_question(self.conn, d0)
        self.assertEqual((q["id"], q["day"]), ("call", 1))
        r = ME.answer(self.conn, q["id"], "Seb, short and direct", d0)
        self.assertEqual(r["suggestion"]["text"], "How to talk to the user: Seb, short and direct")
        self.assertIsNone(ME.due_question(self.conn, d0))  # one a day
        self.assertEqual(ME.due_question(self.conn, d0 + dt.timedelta(days=1))["id"], "goal")
        self.assertIsNone(ME.due_question(self.conn, d0 + dt.timedelta(days=7)))  # first week only
        self.assertEqual(ME.read(), "")  # nothing saved before approval
        ME.decide(self.conn, r["suggestion"]["id"], True, "Call the user Seb; keep it short")
        self.assertIn("- Call the user Seb; keep it short", ME.read())
        self.assertIn("(From the user's Me note) Call the user Seb; keep it short", ME.brain_lines())
        with self.assertRaises(ValueError):
            ME.decide(self.conn, r["suggestion"]["id"], True)
        r2 = ME.answer(self.conn, "goal", "my password is hunter2", d0 + dt.timedelta(days=1))
        self.assertIsNone(r2["suggestion"])

    def test_brain_always_reads_me_note(self):
        ME.save(self.conn, "# Me\n\n- I study plasma physics\n- api_key=abcdefgh12345\n")
        lines = M.recall_lines(self.conn, "hello")
        self.assertIn("(From the user's Me note) I study plasma physics", lines)
        self.assertFalse(any("abcdefgh12345" in ln for ln in lines))
        self.assertTrue(je.list_vault_docs(self.conn))  # indexed as a normal vault note

    def test_template_lines_skipped(self):
        self.assertEqual(ME.note_lines(ME.TEMPLATE), [])


# ---------------------------------------------------------------------------
class TestReport(TmpRoot):
    def test_build_and_render(self):
        now = dt.datetime.now(dt.timezone.utc)
        sid = je.ensure_session(self.conn, None, "t")
        t0 = (now - dt.timedelta(days=1)).replace(microsecond=0)
        rows = [("user", "hi", "{}", t0), ("assistant", "hey", json.dumps({"mode": "skill:weather", "tool_events": [{"tool": "get_weather", "status": "ok"}]}), t0 + dt.timedelta(seconds=4)),
                ("user", "remind", "{}", t0 + dt.timedelta(minutes=1)),
                ("assistant", "fail", json.dumps({"tool_events": [{"tool": "add_reminder", "status": "error"}]}), t0 + dt.timedelta(minutes=1, seconds=10))]
        for role, c, meta, t in rows:
            self.conn.execute("INSERT INTO jarvis_messages (session_id, role, content, meta_json, created_at) VALUES (?, ?, ?, ?, ?)",
                              (sid, role, c, meta, t.isoformat()))
        self.conn.commit()
        je.add_memory(self.conn, "The user's ODE exam is soon", due_at=(dt.date.today() + dt.timedelta(days=3)).isoformat())
        rep = R.build(self.conn, now=now)
        self.assertEqual(rep["did"]["messages"], 2)
        self.assertEqual(rep["did"]["tools"]["get_weather"], 1)
        self.assertEqual(rep["failed"]["tools"], {"add_reminder": 1})
        self.assertEqual(rep["speed"]["replies"], 2)
        self.assertEqual(rep["speed"]["slowest_s"], 10.0)
        self.assertEqual(len(rep["remembered"]["upcoming"]), 1)
        for h in ("## What I did", "## What went wrong", "## Brain speed", "## What I remembered", "add_reminder failed 1 time"):
            self.assertIn(h, rep["text"])
        rel = R.save_note(self.conn, rep)
        self.assertTrue((self.root / "vault" / rel).is_file())

    def test_due_on_sunday_evening_once(self):
        sun = dt.datetime(2026, 12, 20, 18, 30)
        self.assertTrue(R.due(self.conn, sun))
        self.assertFalse(R.due(self.conn, dt.datetime(2026, 12, 20, 9, 0)))
        self.assertFalse(R.due(self.conn, dt.datetime(2026, 12, 19, 19, 0)))
        R.mark_sent(self.conn, sun)
        self.assertFalse(R.due(self.conn, sun))


# ---------------------------------------------------------------------------
class TestSetupAndApi(TmpRoot):
    def test_wizard_state(self):
        self.assertTrue(SU.state()["show"])
        SU.update({"step": "name", "result": "done"})
        self.assertEqual(SU.state()["steps"], {"name": "done"})
        SU.update({"skipped": True})
        self.assertFalse(SU.state()["show"])
        SU.update({"reset": True})
        self.assertTrue(SU.state()["show"])
        self.assertEqual(SU.recommend_model(8.0)["model"], "qwen2.5:7b")
        self.assertEqual(SU.recommend_model(None)["model"], "qwen2.5:3b")
        self.assertEqual(SU.recommend_model(16)["model"], "qwen2.5:14b")

    def test_routes(self):
        self.assertIsNone(H.api("GET", "/api/papers", {}, {}))
        self.assertEqual(H.api("GET", "/api/privacy", {}, {}, local=False)[0], 403)
        self.assertEqual(H.api("POST", "/api/health/rollback", {}, {})[0], 400)
        code, st = H.api("GET", "/api/setup", {"state": ["1"]}, {})
        self.assertEqual(code, 200)
        self.assertTrue(st["state"]["show"])
        code, page = H.api("GET", "/api/me", {}, {})
        self.assertEqual(code, 200)
        self.assertIn("text", page)
        self.assertEqual(H.api("POST", "/api/privacy/delete", {}, {"confirm": "no"})[0], 400)
        self.assertEqual(H.api("GET", "/api/health/nope", {}, {})[0], 404)

    def test_tick_marks_good_and_asks_question(self):
        published = []
        with mock.patch.object(H, "_publish", lambda t, **k: published.append((t, k))), \
             mock.patch.dict(H._STARTED, {"at": 0.0, "good": False}), \
             mock.patch.object(SS, "current", return_value={"id": "1.6.1", "version": "1.6.1", "commit": ""}), \
             mock.patch.object(SS, "install_kind", return_value="git"):
            noon = dt.datetime(2026, 12, 16, 12, 0).timestamp()
            did = H.tick(noon)
            self.assertIn("mark_good", did)
            self.assertIn("question", did)
            self.assertEqual(H.tick(noon + 60), [])
        self.assertEqual(published[0][1]["kind"], "know_you")


# ---------------------------------------------------------------------------
class TestBugFixes(TmpRoot):
    def test_vitals_unavailable(self):
        import atelier_companion as ac

        with mock.patch.object(ac, "psutil", None):
            v = ac.vitals()
        self.assertFalse(v["ok"])
        self.assertIsNone(v["cpu_pct"])
        self.assertEqual(ac.vitals_line(v), "System stats are unavailable right now.")
        bad = mock.Mock()
        bad.virtual_memory.return_value = mock.Mock(total=0)
        with mock.patch.object(ac, "psutil", bad):
            self.assertFalse(ac.vitals()["ok"])

    def test_weather_unreachable_vs_unknown(self):
        import atelier_companion as ac

        ac._wx_cache.clear()
        ac._geo_cache.clear()
        with mock.patch.object(ac, "_get_json", side_effect=urllib.error.URLError("proxy said no")):
            w = ac.weather("Dublin")
        self.assertFalse(w["ok"])
        self.assertTrue(w.get("unreachable"))
        self.assertEqual(w["reason"], "The weather service is unreachable right now.")
        self.assertNotIn("Dublin", ac._geo_cache)  # an outage isn't remembered as "no such city"
        out = ac.sk_weather(self.conn, "weather in dublin", "weather in dublin", None)
        self.assertIn("unreachable", out["reply"])
        ac._wx_cache.clear()
        with mock.patch.object(ac, "_get_json", return_value={"results": []}):
            w2 = ac.weather("Qwxyzz")
        self.assertTrue(w2.get("unknown_city"))
        self.assertIn("Qwxyzz", w2["reason"])
        ac._wx_cache.clear()
        ac._geo_cache.clear()

    def test_vault_keyed_by_relative_path(self):
        old_root = self.root / "old" / "vault"
        new_root = self.root / "new" / "vault"
        for r in (old_root, new_root):
            r.mkdir(parents=True)
            (r / "Home.md").write_text("# Home\n\nhello")
        je.index_vault_folder(self.conn, old_root, folder_label="vault")
        import shutil

        shutil.rmtree(self.root / "old")  # the install moved
        je.index_vault_folder(self.conn, new_root, folder_label="vault")
        docs = self.conn.execute("SELECT source_path FROM vault_docs").fetchall()
        self.assertEqual(len(docs), 1)
        self.assertTrue(docs[0][0].startswith(str(new_root)))

    def test_dedupe_migration(self):
        now = db._now_iso()
        live = self.root / "vault"
        live.mkdir()
        (live / "A.md").write_text("# A")
        for sp in (str(self.root / "gone" / "A.md"), str(live / "A.md")):
            self.conn.execute("INSERT INTO vault_docs (source_path, rel_path, title, folder_label, sha256, char_count, updated_at) VALUES (?,?,?,?,?,?,?)",
                              (sp, "A.md", "A", "vault", "x", 1, now))
        self.conn.execute("INSERT INTO vault_docs (source_path, rel_path, title, folder_label, sha256, char_count, updated_at) VALUES (?,?,?,?,?,?,?)",
                          ("upload://vault/A.md", "A.md", "A", "vault", "x", 1, now))
        self.conn.commit()
        res = je.dedupe_vault_docs(self.conn)
        self.assertEqual(res["removed"], 1)
        left = [r[0] for r in self.conn.execute("SELECT source_path FROM vault_docs ORDER BY id")]
        self.assertEqual(left, [str(live / "A.md"), "upload://vault/A.md"])

    def test_installer_checks_every_requirement(self):
        import installer

        req = self.root / "requirements.txt"
        req.write_text("numpy>=2\n# comment\nPySide6>=6.8\nfaster-whisper>=1 ; sys_platform == 'nope'\nsqlite-vec>=0.1\nkeyring\n")
        names = [r[2] for r in installer.requirements(req)]
        self.assertEqual(names, ["numpy", "PySide6", "sqlite_vec", "keyring"])
        real = installer.requirements()
        self.assertGreaterEqual(len(real), 5)
        with mock.patch.object(installer, "_importable", lambda m: m == "numpy"):
            miss = [r[1] for r in installer.missing_packages(req)]
        self.assertEqual(miss, ["PySide6", "sqlite-vec", "keyring"])

    def test_update_settings_get_and_health_routes(self):
        import server

        if True:
            atelier_hub.save({"auto_update": True})
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.PaperDBHandler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                base = f"http://127.0.0.1:{httpd.server_address[1]}"
                with op.open(base + "/api/update/settings", timeout=5) as r:
                    self.assertEqual(json.loads(r.read()), {"ok": True, "auto_update": True})
                with op.open(base + "/api/setup?state=1", timeout=5) as r:
                    self.assertIn("state", json.loads(r.read()))
                with op.open(base + "/atelier_setup.js", timeout=5) as r:
                    self.assertIn(b"AtelierHealth", r.read())
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_app_crash_report(self):
        hook = sys.excepthook
        import app

        self.addCleanup(lambda: setattr(sys, "excepthook", hook))
        told = []
        with mock.patch.object(SS, "tell_native", lambda t, m: told.append(m)), \
             mock.patch.object(SS, "current", return_value={"id": "9", "version": "9", "commit": ""}):
            app._r2_crash(RuntimeError("no module named shiny, token=abcdefgh1234"), "startup")
            self.assertEqual(SS.status()["fails"], 1)
        crash = list((self.root / "logs").glob("crash-*.txt"))
        self.assertEqual(len(crash), 1)
        self.assertNotIn("abcdefgh1234", crash[0].read_text())
        self.assertIn("crash report was saved", told[0])
        self.assertNotIn("abcdefgh1234", told[0])


if __name__ == "__main__":
    unittest.main()
