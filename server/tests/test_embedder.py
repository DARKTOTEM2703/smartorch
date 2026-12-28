"""Embeddings sin PyTorch: mismo resultado que los índices ya guardados y dependencias completas."""
import ast
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from smartorch.rag import embedder

SERVER = Path(__file__).resolve().parents[1]
MODEL = Path.home() / ".cache/chroma/onnx_models/all-MiniLM-L6-v2/onnx/model.onnx"

GOLDEN = [[-0.05572, 0.056651, -0.066796, 0.009056, -0.109479],
          [-0.070184, 0.018494, -0.073446, -0.085938, -0.015956]]


class _Tokenizer:
    """Un token por letra, con relleno hasta el más largo del lote."""
    def encode_batch(self, texts):
        width = max(map(len, texts))
        return [SimpleNamespace(ids=[ord(c) for c in t] + [0] * (width - len(t)),
                                attention_mask=[1] * len(t) + [0] * (width - len(t))) for t in texts]


class _Session:
    def __init__(self):
        self.shapes = []

    def run(self, _, inputs):
        ids = inputs["input_ids"]
        self.shapes.append(ids.shape)
        # El relleno devuelve valores enormes: si entrara en la media, cambiaría el resultado.
        return [np.stack([np.where(ids == 0, 1e6, ids), np.ones(ids.shape)], axis=-1).astype(np.float32)]


def _fake_model():
    model = embedder._MiniLM.__new__(embedder._MiniLM)
    model._tokenizer, model._session = _Tokenizer(), _Session()
    return model


class EncodeTests(unittest.TestCase):
    def test_keeps_order_ignores_padding_and_normalizes(self):
        texts = [chr(97 + i % 26) * (1 + (i * 7) % 40) for i in range(50)]
        model = _fake_model()
        got = model.encode(texts)
        for text, vector in zip(texts, got):
            expected = np.array([ord(text[0]), 1.0]) / np.hypot(ord(text[0]), 1.0)
            np.testing.assert_allclose(vector, expected, rtol=1e-5)
        self.assertLessEqual(max(rows for rows, _ in model._session.shapes), embedder._BATCH)
        self.assertLess(model._session.shapes[0][1], 40, "los cortos no se rellenan hasta el más largo")

    def test_model_loads_once_with_concurrent_requests(self):
        loads = []

        def slow():
            loads.append(1)
            time.sleep(0.05)
            return object()

        with mock.patch.object(embedder, "_model", None), mock.patch.object(embedder, "_MiniLM", slow):
            threads = [threading.Thread(target=embedder.get_model) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(len(loads), 1)

    @unittest.skipUnless(MODEL.is_file() or os.environ.get("CI"), "el modelo no está descargado en este equipo")
    def test_vectors_match_the_ones_already_indexed(self):
        # Valores de sentence-transformers. Si cambian, los índices de los usuarios dejan de servir.
        vectors = embedder.embed(["def suma(a, b): return a + b", "¿Dónde se valida la API key?"])
        np.testing.assert_allclose(vectors[:, :5], GOLDEN, atol=1e-4)


class NoRagTests(unittest.TestCase):
    """`--no-rag` promete «sin embeddings»: tampoco al abrir un proyecto nuevo."""

    def test_nothing_is_embedded_and_the_project_stays_pending(self):
        from smartorch.api import server
        from smartorch.core import datadir, workspaces
        from smartorch.rag import store
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as data, \
                mock.patch.object(datadir, "DATA_DIR", data), mock.patch.object(embedder, "_MiniLM") as load:
            Path(root, "a.py").write_text("def f(): pass\n", encoding="utf-8")
            with mock.patch.object(embedder, "enabled", False):
                self.assertEqual(server._build_rag_index(root), 0)
                self.assertFalse(store.collection_ready())
                self.assertRaises(RuntimeError, embedder.embed_one, "texto que no está en la caché")
                self.assertTrue(workspaces.is_registered(root, indexed=embedder.enabled))
            load.assert_not_called()
            self.assertFalse(workspaces.is_registered(root, indexed=embedder.enabled), "sin --no-rag se indexa")


class DependencyTests(unittest.TestCase):
    PACKAGES = {"sklearn": "scikit-learn"}
    WITH_FASTAPI = {"pydantic", "starlette"}
    OPTIONAL = {"yara", "certifi"}  # se importan en un try y tienen alternativa

    def test_server_does_not_load_pytorch(self):
        code = ("import sys; import smartorch.api.server, smartorch.rag.embedder, smartorch.core.context_store;"
                "print([m for m in ('torch', 'transformers', 'sentence_transformers') if m in sys.modules])")
        out = subprocess.run([sys.executable, "-c", code], cwd=SERVER, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.stdout.strip().splitlines()[-1:], ["[]"], out.stderr[-800:])

    def test_every_import_is_declared(self):
        """psutil se usaba sin declararlo: en una instalación limpia el monitor de carga leía siempre 0."""
        used = {}
        for path in (SERVER / "smartorch").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                         else [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else [])
                for name in names:
                    used.setdefault(name.split(".")[0], os.path.relpath(path, SERVER))
        external = {self.PACKAGES.get(n, n): where for n, where in used.items()
                    if n not in sys.stdlib_module_names and n != "smartorch" and n not in self.OPTIONAL | self.WITH_FASTAPI}
        name = r"([A-Za-z0-9_-]+)(?:\[[^\]]*\])?>="
        project = (SERVER / "pyproject.toml").read_text(encoding="utf-8")
        declared = set(re.findall(r'"' + name, project.split("\ndependencies = [")[1].split("\n]")[0]))
        listed = set(re.findall(r"^" + name, (SERVER / "requirements.txt").read_text(encoding="utf-8"), re.M))
        self.assertEqual(declared, listed, "pyproject.toml y requirements.txt (Docker) deben coincidir")
        for package, where in external.items():
            self.assertIn(package, declared, f"{where} lo importa y no está en pyproject.toml")


if __name__ == "__main__":
    unittest.main()
