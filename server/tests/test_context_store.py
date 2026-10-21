"""Tests para smartorch.core.context_store — ring buffer semántico."""
import sys, os, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import unittest
from unittest import mock
from pathlib import Path
import smartorch.core.context_store as cs_mod
from smartorch.core.context_store import (
    ContextStore, ContextSegment, _cosine, _encode, _decode,
)


def _tmp_store(session: str = "test-session") -> ContextStore:
    """Crea un ContextStore apuntando a un directorio temporal."""
    tmpdir = Path(tempfile.mkdtemp(prefix="so-ctxtest-"))
    with mock.patch.object(cs_mod, "DATA_DIR", tmpdir):
        store = ContextStore.__new__(ContextStore)
        store._sid = session
        store._conn = cs_mod._db.__wrapped__(str(tmpdir / f"{session}.db")) if hasattr(cs_mod._db, "__wrapped__") else None

    # Construcción real apuntando al dir temporal
    real_store = object.__new__(ContextStore)
    real_store._sid = session

    import sqlite3, time as _time
    ctx_dir = tmpdir
    ctx_dir.mkdir(parents=True, exist_ok=True)
    path = ctx_dir / f"{session}.db"
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS segments (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            role      TEXT NOT NULL,
            content   TEXT NOT NULL,
            tool_name TEXT,
            ts        REAL NOT NULL,
            evicted   INTEGER DEFAULT 0,
            summary   TEXT,
            embedding BLOB
        )
    """)
    conn.commit()
    real_store._conn = conn
    return real_store


class TestContextStoreBasicOps(unittest.TestCase):
    def setUp(self):
        self.store = _tmp_store()

    def tearDown(self):
        self.store.close()

    def test_append_and_active_messages(self):
        with mock.patch.object(cs_mod, "_embed", return_value=None):
            self.store.append("user", "Hola, como estas?")
            self.store.append("assistant", "Bien, gracias.")
        msgs = self.store.active_messages()
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "user")
        self.assertEqual(msgs[1]["role"], "assistant")

    def test_active_messages_preserves_order(self):
        with mock.patch.object(cs_mod, "_embed", return_value=None):
            for i in range(5):
                self.store.append("user", f"mensaje {i}")
        msgs = self.store.active_messages()
        contents = [m["content"] for m in msgs]
        self.assertEqual(contents, [f"mensaje {i}" for i in range(5)])

    def test_append_returns_positive_id(self):
        with mock.patch.object(cs_mod, "_embed", return_value=None):
            seg_id = self.store.append("user", "test")
        self.assertGreater(seg_id, 0)

    def test_total_chars(self):
        with mock.patch.object(cs_mod, "_embed", return_value=None):
            self.store.append("user", "a" * 100)
            self.store.append("assistant", "b" * 200)
        self.assertEqual(self.store.total_chars(), 300)


class TestContextStoreEviction(unittest.TestCase):
    def setUp(self):
        self.store = _tmp_store("evict-session")

    def tearDown(self):
        self.store.close()

    def test_compact_evicts_old_messages(self):
        with mock.patch.object(cs_mod, "_embed", return_value=None):
            for i in range(10):
                self.store.append("user", "x" * 300)
                self.store.append("assistant", "y" * 300)

        total_before = self.store.total_chars()
        self.assertGreater(total_before, 3000)

        # budget > 4 * 300 = 1200 (protected turns), pero menor que el total
        evicted = self.store.compact_to_budget(1500)
        self.assertTrue(evicted)
        self.assertLessEqual(self.store.total_chars(), 1500)

    def test_no_eviction_when_within_budget(self):
        with mock.patch.object(cs_mod, "_embed", return_value=None):
            self.store.append("user", "corto")
        evicted = self.store.compact_to_budget(10000)
        self.assertFalse(evicted)

    def test_system_messages_not_evicted(self):
        with mock.patch.object(cs_mod, "_embed", return_value=None):
            self.store.append("system", "System prompt " * 50)
            for i in range(5):
                self.store.append("user", "x" * 200)
                self.store.append("assistant", "y" * 200)

        self.store.compact_to_budget(100)

        active = self.store.active_messages()
        system_msgs = [m for m in active if m["role"] == "system"]
        self.assertEqual(len(system_msgs), 1)

    def test_last_4_turns_protected(self):
        with mock.patch.object(cs_mod, "_embed", return_value=None):
            for i in range(10):
                self.store.append("user", f"msg{i} " * 50)

        self.store.compact_to_budget(50)

        active = self.store.active_messages()
        # Los últimos KEEP_LAST_TURNS = 4 mensajes deben sobrevivir
        self.assertGreaterEqual(len(active), 4)

    def test_evict_with_summarize_callable(self):
        with mock.patch.object(cs_mod, "_embed", return_value=None):
            seg_id = self.store.append("user", "contenido largo para evictar")

        summarize_called = []

        def fake_summarize(content):
            summarize_called.append(content)
            return "resumen"

        self.store.evict([seg_id], summarize_with=fake_summarize)
        self.assertEqual(len(summarize_called), 1)
        active = self.store.active_messages()
        contents = [m["content"] for m in active]
        self.assertNotIn("contenido largo para evictar", contents)


class TestContextStoreRecall(unittest.TestCase):
    def setUp(self):
        self.store = _tmp_store("recall-session")

    def tearDown(self):
        self.store.close()

    def test_recall_without_embedder_returns_empty(self):
        with mock.patch.object(cs_mod, "_embed", return_value=None):
            self.store.append("user", "algo")
        result = self.store.recall("algo")
        self.assertEqual(result, [])

    def test_recall_returns_high_similarity_segments(self):
        vec = [1.0, 0.0, 0.0]

        with mock.patch.object(cs_mod, "_embed", return_value=vec):
            seg_id = self.store.append("user", "algo")
            self.store.evict([seg_id])

        with mock.patch.object(cs_mod, "_embed", return_value=vec):
            result = self.store.recall("algo", min_similarity=0.5)

        self.assertEqual(len(result), 1)
        self.assertIsInstance(result[0], ContextSegment)


class TestVectorHelpers(unittest.TestCase):
    def test_encode_decode_roundtrip(self):
        vec = [0.1, 0.5, -0.3, 0.9]
        blob = _encode(vec)
        restored = _decode(blob)
        self.assertEqual(len(restored), len(vec))
        for a, b in zip(vec, restored):
            self.assertAlmostEqual(a, b, places=5)

    def test_cosine_identical(self):
        v = [1.0, 0.0, 0.0]
        self.assertAlmostEqual(_cosine(v, v), 1.0, places=5)

    def test_cosine_orthogonal(self):
        a = [1.0, 0.0]
        b = [0.0, 1.0]
        self.assertAlmostEqual(_cosine(a, b), 0.0, places=4)


if __name__ == "__main__":
    unittest.main()
