"""
Embeddings semánticos con all-MiniLM-L6-v2 en ONNX Runtime.

Es el mismo modelo que se usaba con sentence-transformers, sin arrastrar PyTorch: los índices ya
guardados siguen sirviendo. Suele correr en el mismo equipo que Ollama y el editor, así que usa la
mitad de los núcleos y no retiene memoria entre lotes.
"""
import hashlib
import logging
import os
import threading
from collections import OrderedDict

import numpy as np

logger = logging.getLogger(__name__)

MODEL_NAME = "all-MiniLM-L6-v2"
_MAX_TOKENS = 256  # el mismo límite con el que se crearon los índices
_BATCH = 16

enabled = True  # `serve --no-rag` lo apaga: ni se carga el modelo ni se indexa

_model = None
_model_lock = threading.Lock()  # dos hilos a la vez cargarían el modelo dos veces

# Cache LRU — evita recalcular embeddings de queries repetidas
_CACHE_MAX = 512
_cache: OrderedDict = OrderedDict()


def _cache_key(text: str) -> str:
    return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()


class _MiniLM:
    def __init__(self):
        import onnxruntime as ort
        from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2 as Bundle
        from tokenizers import Tokenizer

        Bundle()._download_model_if_not_exists()  # la primera vez lo descarga (~80 MB) y verifica su SHA-256
        folder = os.path.join(Bundle.DOWNLOAD_PATH, Bundle.EXTRACTED_FOLDER_NAME)
        self._tokenizer = Tokenizer.from_file(os.path.join(folder, "tokenizer.json"))
        self._tokenizer.enable_truncation(max_length=_MAX_TOKENS)
        self._tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")

        options = ort.SessionOptions()
        options.log_severity_level = 3
        options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")  # sin espera activa entre lotes
        options.enable_cpu_mem_arena = False  # la arena guarda el pico de memoria para siempre
        self._session = ort.InferenceSession(os.path.join(folder, "model.onnx"), options, providers=["CPUExecutionProvider"])

    def encode(self, texts: list[str]) -> np.ndarray:
        # Por longitud: así un texto corto no se rellena hasta el tamaño del más largo.
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        out: list = [None] * len(texts)
        for start in range(0, len(order), _BATCH):
            picked = order[start:start + _BATCH]
            encoded = self._tokenizer.encode_batch([texts[i] for i in picked])
            ids = np.array([e.ids for e in encoded], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            hidden = self._session.run(None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)})[0]
            weights = mask[..., None].astype(np.float32)
            vectors = (hidden * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1e-9)
            vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)
            for i, vector in zip(picked, vectors):
                out[i] = vector
        return np.stack(out)


def get_model() -> _MiniLM:
    global _model
    if not enabled:
        raise RuntimeError("embeddings desactivados con --no-rag")
    with _model_lock:
        if _model is None:
            logger.info(f"[EMBED] Cargando modelo {MODEL_NAME}...")
            _model = _MiniLM()
            logger.info("[EMBED] Modelo listo")
        return _model


def embed(texts: list[str]) -> np.ndarray:
    """Genera embeddings normalizados para una lista de textos."""
    if not texts:
        return np.array([])
    return get_model().encode(texts)


def embed_one(text: str) -> np.ndarray:
    """Embedding de un solo texto con cache LRU."""
    key = _cache_key(text)
    if key in _cache:
        _cache.move_to_end(key)
        logger.debug("[EMBED] Cache hit")
        return _cache[key]

    vec = embed([text])[0]

    _cache[key] = vec
    _cache.move_to_end(key)
    if len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)

    return vec


def cache_stats() -> dict:
    return {"size": len(_cache), "max": _CACHE_MAX}
