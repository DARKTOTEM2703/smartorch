"""Lo que pasa en equipos reales: apagones, sin internet, Ollama apagado o sin modelos."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from smartorch.api import server
from smartorch.config import API_KEY
from smartorch.core import datadir, history, workspaces
from smartorch.rag import embedder, store


class Case(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix="so-data-"))
        self.root = tempfile.mkdtemp(prefix="so-proy-")
        Path(self.root, "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        for p in (mock.patch.object(datadir, "DATA_DIR", str(self.data)),
                  mock.patch.object(store, "DB_DIR", self.data / "rag"), mock.patch.object(store, "_collection", None),
                  mock.patch.object(history, "DB_PATH", str(self.data / "history.db")), mock.patch.object(history, "_ready", False),
                  mock.patch.dict(server._indexing, clear=True)):
            p.start()
            self.addCleanup(p.stop)


class DamagedFiles(Case):
    def test_history_starts_over_and_keeps_a_copy(self):
        broken = b"esto no es sqlite" * 100
        (self.data / "history.db").write_bytes(broken)
        with self.assertLogs(history.logger, "ERROR"):
            history.save_turn("c1", "web", "hola", "qué tal")
        self.assertEqual([c["id"] for c in history.list_conversations()], ["c1"])
        self.assertEqual((self.data / "history.db.dañado").read_bytes(), broken)

    def test_a_busy_history_is_not_discarded(self):
        history.save_turn("c1", "web", "hola", "qué tal")
        with mock.patch.object(history, "_ready", False), \
                mock.patch.object(history, "_prepare", side_effect=sqlite3.OperationalError("database is locked")):
            self.assertRaises(sqlite3.OperationalError, history.list_conversations)
        self.assertEqual(len(history.list_conversations()), 1)

    def test_damaged_index_is_set_aside_and_projects_are_indexed_again(self):
        workspaces.register(self.root)
        (self.data / "rag").mkdir()
        (self.data / "rag" / "chroma.sqlite3").write_bytes(b"tampoco es sqlite" * 100)
        with self.assertLogs(store.logger, "ERROR"):
            self.assertFalse(store.collection_ready())
        self.assertTrue((self.data / "rag.dañado" / "chroma.sqlite3").is_file())
        self.assertFalse(workspaces.is_registered(self.root, indexed=True))
        self.assertTrue(workspaces.is_registered(self.root))

    def test_second_damage_does_not_overwrite_the_first_copy(self):
        for text in ("uno", "dos"):
            (self.data / "x.db").write_text(text, encoding="utf-8")
            (self.data / "x.db-wal").write_text(text, encoding="utf-8")
            datadir.set_aside(str(self.data / "x.db"))
        self.assertEqual([(self.data / n).read_text(encoding="utf-8") for n in ("x.db.dañado", "x.db.dañado2")], ["uno", "dos"])
        self.assertTrue((self.data / "x.db.dañado2-wal").is_file())
        self.assertFalse((self.data / "x.db-wal").exists())


class IndexingInterrupted(Case):
    def test_failed_index_stays_pending_and_waits_before_retrying(self):
        jobs = []
        with mock.patch("threading.Thread", lambda target, daemon: mock.Mock(start=lambda: jobs.append(target()))):
            with mock.patch.object(embedder, "embed", side_effect=OSError("sin red")):
                server._ensure_indexed(self.root)
                self.assertFalse(workspaces.is_registered(self.root, indexed=True))
                server._ensure_indexed(self.root)
            self.assertEqual(len(jobs), 1, "no se reintenta en cada mensaje")
            server._indexing.update({k: 0 for k in server._indexing})  # pasó el tiempo de espera
            with mock.patch.object(embedder, "embed", side_effect=lambda t: __import__("numpy").ones((len(t), 384))):
                server._ensure_indexed(self.root)
        self.assertTrue(workspaces.is_registered(self.root, indexed=True))
        self.assertGreater(store.root_chunk_count(workspaces.canonical(self.root)), 0)


class OllamaDown(Case):
    def test_autocomplete_answers_503_with_the_reason(self):
        with mock.patch.object(server.ollama, "generate", side_effect=ConnectionError("Ollama no disponible")):
            r = TestClient(server.app).post("/v1/completions", json={"prompt": "def f("},
                                            headers={"Authorization": f"Bearer {API_KEY}"})
        self.assertEqual((r.status_code, r.json()["detail"]), (503, "Ollama no disponible"))


if __name__ == "__main__":
    unittest.main()
