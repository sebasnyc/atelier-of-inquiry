import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

import atelier_companion as ac
import atelier_memory as M
import atelier_tools as T
import db
import jarvis_engine as je


class FakeBrain:
    def __init__(self, reply=None, online=True):
        self.reply = reply if reply is not None else json.dumps({
            "summary": "The user planned the tokamak lab writeup.",
            "facts": [
                {"text": "The user is writing a lab report on tokamak confinement", "category": "project"},
                {"text": "The user prefers SI units in derivations", "category": "preference"},
                {"text": "The user's password is hunter2", "category": "fact"},
            ]})
        self.online, self.calls = online, []

    def brain_status(self):
        return {"online": self.online}

    def complete(self, msgs, max_tokens=400):
        self.calls.append(msgs)
        return "```json\n" + self.reply + "\n```"


class FakeEmb:
    name = "fake-emb"

    def __init__(self):
        self.calls = 0

    def embed(self, texts, query=False, timeout=0):
        self.calls += 1
        out = []
        for t in texts:
            t = t.lower()
            v = np.array([("plasma" in t or "tokamak" in t or "fusion" in t) * 1.0, ("cook" in t or "pasta" in t or "food" in t) * 1.0, 0.1], dtype=np.float32)
            out.append(v / np.linalg.norm(v))
        return np.array(out)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.sqlite"
        db.init_db(self.path)
        self.conn = db.get_connection(self.path)
        self.addCleanup(self.conn.close)
        self.brain = FakeBrain()
        for p in (mock.patch.object(M, "_brain", lambda: self.brain), mock.patch.object(M, "_embedder", lambda c: None)):
            p.start()
            self.addCleanup(p.stop)
        M._TRIED.clear()

    def opener(self):
        orig, path = db.get_connection, self.path
        return lambda *a: orig(path)

    def chat(self, *pairs, sid=None):
        sid = je.ensure_session(self.conn, sid, "t")
        for u, a in pairs:
            je.append_message(self.conn, sid, "user", u)
            je.append_message(self.conn, sid, "assistant", a)
        return sid

    def age(self, sid, minutes):
        t = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).replace(microsecond=0).isoformat()
        self.conn.execute("UPDATE jarvis_messages SET created_at = ? WHERE session_id = ?", (t, sid))
        self.conn.commit()


class TestSchema(Base):
    def test_additive_and_idempotent(self):
        je.add_memory(self.conn, "existing fact")
        M._DONE.clear()
        M.ensure(self.conn)
        M._DONE.clear()
        M.ensure(self.conn)
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master")}
        self.assertTrue({"memory_episodes", "memory_candidates", "memory_private", "memory_vecs"} <= names)
        self.assertEqual([m["content"] for m in je.list_memory(self.conn)], ["existing fact"])


class TestPropose(Base):
    def test_propose_pending_nothing_saved(self):
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."), ("Use SI units for everything please", "Will do."))
        ep = M.propose(self.conn, sid)
        self.assertEqual(ep["status"], "pending")
        self.assertEqual(len(ep["facts"]), 2)  # password fact filtered
        self.assertNotIn("hunter2", json.dumps(ep))
        self.assertEqual(je.list_memory(self.conn), [])
        self.assertIsNone(M.propose(self.conn, sid))  # nothing new since

    def test_dedupes_known_facts(self):
        je.add_memory(self.conn, "The user prefers SI units in derivations", category="preference")
        sid = self.chat(("I'm writing up the tokamak confinement lab", "ok"), ("and SI units as always please", "ok"))
        ep = M.propose(self.conn, sid)
        self.assertEqual([f["category"] for f in ep["facts"]], ["project"])

    def test_approve_with_edits(self):
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."), ("Use SI units for everything please", "Will do."))
        ep = M.propose(self.conn, sid)
        f1, f2 = ep["facts"]
        res = T.execute_confirmed(self.conn, "memory_approve", {"episode_id": ep["id"], "facts": [
            {"id": f1["id"], "keep": True, "text": "Writing a tokamak lab report (due Friday)"}, {"id": f2["id"], "keep": False}]})
        self.assertEqual(res["facts_saved"], 1)
        mem = je.list_memory(self.conn, status="active")
        self.assertEqual([m["content"] for m in mem], ["Writing a tokamak lab report (due Friday)"])
        self.assertEqual(mem[0]["category"], "project")
        out = M.list_all(self.conn)
        self.assertEqual(len(out["episodes"]), 1)
        self.assertEqual(out["pending"], [])
        with self.assertRaises(ValueError):
            M.approve(self.conn, ep["id"])

    def test_dismiss(self):
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."), ("Use SI units for everything please", "Will do."))
        ep = M.propose(self.conn, sid)
        T.execute_confirmed(self.conn, "memory_dismiss", {"episode_id": ep["id"]})
        self.assertEqual(je.list_memory(self.conn), [])
        self.assertEqual(M.list_all(self.conn)["episodes"], [])

    def test_empty_reply_skips(self):
        self.brain.reply = '{"summary": "", "facts": []}'
        sid = self.chat(("What's the Debye length formula again?", "..."), ("and for electrons only?", "..."))
        self.assertIsNone(M.propose(self.conn, sid))
        self.assertEqual(M._done_upto(self.conn, sid), self.conn.execute("SELECT MAX(id) FROM jarvis_messages").fetchone()[0])

    def test_garbage_reply(self):
        self.brain.reply = "sorry, no json here"
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."), ("Use SI units please", "ok"))
        self.assertIsNone(M.propose(self.conn, sid))


class TestPrivacy(Base):
    def test_private_session_never_proposed(self):
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."), ("Use SI units for everything please", "Will do."))
        M.set_private(self.conn, sid, True)
        self.assertIsNone(M.propose(self.conn, sid))
        self.age(sid, 60)
        self.assertEqual(M.quiet_sessions(self.conn), [])
        M.set_private(self.conn, sid, False)
        self.assertIsNone(M.propose(self.conn, sid))  # messages from the private stretch stay out
        self.assertEqual(self.brain.calls, [])

    def test_off_the_record_skill(self):
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."))
        out = ac.route(self.conn, "off the record")
        self.assertEqual(out["skill"], "private")
        self.assertTrue(M.is_private(self.conn, sid))
        ac.route(self.conn, "let's go on the record")
        self.assertFalse(M.is_private(self.conn, sid))

    def test_disabled(self):
        M.save_settings(self.conn, {"enabled": False})
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."), ("Use SI units for everything please", "Will do."))
        self.assertIsNone(M.propose(self.conn, sid))


class TestQuiet(Base):
    def test_quiet_job_publishes_bubble(self):
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."), ("Use SI units for everything please", "Will do."))
        busy = self.chat(("Quick question about Langmuir probes and sheaths", "..."), ("And the Bohm criterion too please", "..."))
        self.assertEqual(M.quiet_sessions(self.conn), [])
        self.age(sid, 30)
        self.assertEqual(M.quiet_sessions(self.conn), [sid])
        pub = []
        with mock.patch.object(M.db, "get_connection", self.opener()):
            ids = M.quiet_job(lambda *a, **k: pub.append((a, k)))
        self.assertEqual(len(ids), 1)
        (typ, text), kw = pub[0]
        self.assertEqual(typ, "bubble")
        self.assertEqual(kw["kind"], "memory_proposal")
        self.assertEqual([p["action"] for p in kw["pending_actions"]], ["memory_approve", "memory_dismiss"])
        self.assertIn("Nothing is saved", text)
        self.assertEqual(M.quiet_sessions(self.conn), [])
        self.assertNotIn(busy, M.quiet_sessions(self.conn))

    def test_offline_brain_does_nothing(self):
        self.brain.online = False
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."), ("Use SI units for everything please", "Will do."))
        self.age(sid, 30)
        with mock.patch.object(M.db, "get_connection", self.opener()):
            self.assertEqual(M.quiet_job(lambda *a, **k: None), [])
        self.assertEqual(self.brain.calls, [])

    def test_wrap_up_attaches_proposal(self):
        self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."))
        je.append_message(self.conn, M.current_session(self.conn), "user", "wrap up")
        with mock.patch.object(ac, "_phrase", lambda c, i, f, fb, max_tokens=0: fb), mock.patch.object(ac, "_daily", lambda c: {"rel_path": "Daily/x.md", "content": ""}), \
                mock.patch.object(ac.je, "save_vault_note", lambda *a: None):
            out = ac.route(self.conn, "wrap up")
        self.assertEqual(out["skill"], "wrap_up")
        self.assertEqual([p["action"] for p in out["pending_actions"]], ["memory_approve", "memory_dismiss"])


class TestRecall(Base):
    def seed(self):
        a = je.add_memory(self.conn, "The user is building a tokamak plasma simulation in Python", category="project")
        b = je.add_memory(self.conn, "The user cooks pasta every Sunday", category="fact")
        c = je.add_memory(self.conn, "The user prefers concise answers", category="preference")
        je.add_memory(self.conn, "Buy milk", category="reminder")
        return a, b, c

    def test_keyword_recall(self):
        a, b, c = self.seed()
        got = M.recall(self.conn, "how should I structure my tokamak simulation code?")
        self.assertEqual([g["id"] for g in got], [a["id"]])
        self.assertEqual(M.recall(self.conn, "quantum chromodynamics lattice"), [])

    def test_empty_query_prefers_preferences_small_budget(self):
        a, b, c = self.seed()
        got = M.recall(self.conn, "hello")
        self.assertEqual(got[0]["id"], c["id"])
        self.assertLessEqual(len(got), 4)
        self.assertNotIn("Buy milk", [g["text"] for g in got])

    def test_semantic_recall_and_cache(self):
        a, b, c = self.seed()
        emb = FakeEmb()
        with mock.patch.object(M, "_embedder", lambda c: emb), mock.patch.object(M.rag_engine, "_qvec", lambda e, q: e.embed([q])[0]):
            got = M.recall(self.conn, "what's for dinner, any food ideas?")
            self.assertIn(b["id"], [g["id"] for g in got])
            self.assertNotIn(a["id"], [g["id"] for g in got])
            n = emb.calls
            M.recall(self.conn, "fusion reactor")
            self.assertEqual(emb.calls, n + 1)  # only the query; item vectors cached
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM memory_vecs").fetchone()[0], 3)

    def test_episode_recall_and_persona(self):
        self.seed()
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."), ("Use SI units for everything please", "Will do."))
        ep = M.propose(self.conn, sid)
        M.approve(self.conn, ep["id"])
        lines = M.recall_lines(self.conn, "tokamak lab report")
        self.assertTrue(any(l.startswith("(Earlier conversation") for l in lines))
        self.assertLessEqual(len(lines), 7)
        with mock.patch.object(ac.brain, "persona_prompt", lambda ctx: "\n".join(ctx["memories"])), mock.patch.object(ac, "weather", lambda: {}), \
                mock.patch.object(ac, "today_plan", lambda c: []):
            p = ac._persona(self.conn, False, "tokamak lab")
        self.assertIn("tokamak", p)
        self.assertNotIn("pasta", p)


class TestEditApiTools(Base):
    def test_api_list_edit_delete(self):
        f = je.add_memory(self.conn, "The user studies at BMCC", category="fact")
        st, out = M.api(self.conn, "GET", "/api/memory", {}, {})
        self.assertEqual(st, 200)
        self.assertEqual(out["facts"][0]["id"], f["id"])
        st, out = M.api(self.conn, "PATCH", f"/api/memory/fact/{f['id']}", {}, {"text": "The user studies EE at BMCC", "category": "project"})
        self.assertEqual(st, 200)
        self.assertEqual(je.list_memory(self.conn)[0]["content"], "The user studies EE at BMCC")
        st, _ = M.api(self.conn, "PATCH", f"/api/memory/fact/{f['id']}", {}, {"text": ""})
        self.assertEqual(st, 400)
        st, out = M.api(self.conn, "DELETE", f"/api/memory/fact/{f['id']}", {}, {})
        self.assertTrue(out["deleted"])
        self.assertEqual(M.api(self.conn, "DELETE", "/api/memory/fact/999", {}, {})[0], 404)
        self.assertIsNone(M.api(self.conn, "GET", "/api/papers", {}, {}))
        self.assertEqual(M.api(self.conn, "GET", "/api/memory/nope", {}, {})[0], 404)

    def test_api_propose_private_settings(self):
        sid = self.chat(("I'm writing up the tokamak confinement lab tonight", "Good."))
        st, out = M.api(self.conn, "POST", "/api/memory/propose", {}, {"session_id": sid})
        self.assertTrue(out["ok"])
        eid = out["episode"]["id"]
        st, out = M.api(self.conn, "POST", f"/api/memory/proposals/{eid}/approve", {}, {"summary": "Edited summary"})
        self.assertEqual(out["facts_saved"], 2)
        self.assertEqual(M.list_all(self.conn)["episodes"][0]["summary"], "Edited summary")
        st, out = M.api(self.conn, "POST", "/api/memory/private", {}, {"session_id": sid, "private": True})
        self.assertTrue(out["private"])
        self.assertFalse(M.api(self.conn, "POST", "/api/memory/propose", {}, {"session_id": sid})[1]["ok"])
        self.assertEqual(M.api(self.conn, "POST", "/api/memory/settings", {}, {"quiet_minutes": 5})[1]["quiet_minutes"], 5)

    def test_agent_tools_stage_only(self):
        f = je.add_memory(self.conn, "The user is building a tokamak simulation", category="project")
        r = T.run(self.conn, "memory_search", {"query": "tokamak simulation"})
        self.assertIn(str(f["id"]), r["result"])
        r = T.run(self.conn, "forget_memory", {"kind": "fact", "id": f["id"]})
        self.assertEqual(r["pending_actions"][0]["action"], "memory_forget")
        self.assertEqual(len(je.list_memory(self.conn)), 1)
        r = T.run(self.conn, "edit_memory", {"kind": "fact", "id": f["id"], "text": "Building a stellarator sim"})
        T.execute_confirmed(self.conn, r["pending_actions"][0]["action"], r["pending_actions"][0]["params"])
        self.assertEqual(je.list_memory(self.conn)[0]["content"], "Building a stellarator sim")
        T.execute_confirmed(self.conn, "memory_forget", {"kind": "fact", "id": f["id"]})
        self.assertEqual(je.list_memory(self.conn), [])


if __name__ == "__main__":
    unittest.main()
