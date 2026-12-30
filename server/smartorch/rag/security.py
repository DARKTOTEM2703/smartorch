"""
RAG de seguridad — indexa HackTricks y PayloadsAllTheThings localmente.

Fuentes:
  - HackTricks (gitbook en markdown): conocimiento de pentesting ofensivo
  - PayloadsAllTheThings: payloads y bypass para distintas vulnerabilidades

Los datos se clonan en RAG_SECURITY_DIR (ver _security_dir)
y se indexan en una coleccion ChromaDB separada ("security") para no mezclar
con el RAG de codigo.

Uso:
  from smartorch.rag.security import search, index, needs_index

  # buscar contexto relevante para una query de pentest
  results = search("sql injection bypass waf")

  # indexar (clonar + chunking + embedding) — solo la primera vez o para actualizar
  index()
"""
import hashlib
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Optional

from smartorch.core import datadir

logger = logging.getLogger(__name__)

# ── Rutas ─────────────────────────────────────────────────────────────────────

def _security_dir() -> Path:
    """SMARTORCH_SECURITY_RAG_DIR; si no, la carpeta de datos del usuario. Se respeta un índice ya creado en la ruta antigua."""
    custom = os.environ.get("SMARTORCH_SECURITY_RAG_DIR", "").strip()
    if custom:
        return Path(custom).expanduser()
    old = Path(r"E:\smartorch-project\rag-data")
    # fuera de Windows esa ruta es un nombre relativo: crearía una carpeta rara donde se arranque
    if os.name == "nt" and old.is_dir():
        return old
    return Path(datadir.DATA_DIR) / "rag-security"


RAG_SECURITY_DIR = _security_dir()
CHROMA_SECURITY_DIR = RAG_SECURITY_DIR / "security-rag"

SOURCES = [
    {
        "name": "hacktricks",
        "repo": "https://github.com/HackTricks-wiki/hacktricks.git",
        "dir":  RAG_SECURITY_DIR / "hacktricks",
        "exts": {".md"},
        "depth": 1,
    },
    {
        "name": "payloadsallthethings",
        "repo": "https://github.com/swisskyrepo/PayloadsAllTheThings.git",
        "dir":  RAG_SECURITY_DIR / "PayloadsAllTheThings",
        "exts": {".md"},
        "depth": 1,
    },
]

CHUNK_SIZE  = 400   # palabras por chunk
CHUNK_STEP  = 300   # solapamiento de 100 palabras

# Archivos / carpetas sin valor para pentesting
_SKIP_DIRS  = {"node_modules", ".git", "__pycache__", "SUMMARY", "images", "assets", ".gitbook"}
_SKIP_FILES = {"README.md", "SUMMARY.md", "LICENSE", "CONTRIBUTING.md", ".gitignore"}

# ── Coleccion ChromaDB de seguridad ───────────────────────────────────────────

_sec_collection = None


def _collection():
    global _sec_collection
    if _sec_collection is not None:
        return _sec_collection
    import chromadb
    CHROMA_SECURITY_DIR.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(CHROMA_SECURITY_DIR))
    _sec_collection = client.get_or_create_collection(
        name="security",
        metadata={"hnsw:space": "cosine"},
    )
    return _sec_collection


def needs_index() -> bool:
    """True si la coleccion esta vacia (nunca se indexo o fue borrada)."""
    try:
        return _collection().count() == 0
    except Exception as exc:
        logger.warning("[SECURITY] needs_index: %s: %s", type(exc).__name__, exc)
        return True


def chunk_count() -> int:
    try:
        return _collection().count()
    except Exception as exc:
        logger.warning("[SECURITY] chunk_count: %s: %s", type(exc).__name__, exc)
        return 0


# ── Clonado ───────────────────────────────────────────────────────────────────

def _clone_or_pull(src: dict) -> bool:
    target: Path = src["dir"]
    repo: str    = src["repo"]
    depth        = src.get("depth", 1)
    if target.exists() and (target / ".git").exists():
        logger.info(f"[SEC-RAG] Actualizando {src['name']} ...")
        r = subprocess.run(["git", "-C", str(target), "pull", "--ff-only", "-q"],
                           capture_output=True, text=True)
        return r.returncode == 0
    logger.info(f"[SEC-RAG] Clonando {src['name']} (depth={depth}) ...")
    RAG_SECURITY_DIR.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        ["git", "clone", "--depth", str(depth), "-q", repo, str(target)],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        logger.error(f"[SEC-RAG] Error clonando {repo}: {r.stderr[:300]}")
        return False
    return True


# ── Chunking ──────────────────────────────────────────────────────────────────

def _words(text: str) -> list[str]:
    return text.split()


def _chunk_text(text: str, path: str, source: str) -> list[dict]:
    words = _words(text)
    if len(words) < 30:
        return []
    chunks = []
    i = 0
    while i < len(words):
        piece = " ".join(words[i : i + CHUNK_SIZE])
        if len(piece.strip()) > 50:
            cid = hashlib.md5(f"{path}:{i}".encode()).hexdigest()[:16]
            chunks.append({
                "id": cid,
                "text": piece,
                "metadata": {"file": path, "source": source, "offset": i},
            })
        i += CHUNK_STEP
    return chunks


def _iter_files(src: dict):
    root: Path = src["dir"]
    exts        = src["exts"]
    name        = src["name"]
    for fpath in root.rglob("*"):
        if not fpath.is_file():
            continue
        if fpath.suffix not in exts:
            continue
        if fpath.name in _SKIP_FILES:
            continue
        if any(part in _SKIP_DIRS for part in fpath.parts):
            continue
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
            # Quitar bloques de codigo muy largos — no aportan al retrieval semantico
            text = re.sub(r"```[\s\S]{2000,?}```", "[code block omitido]", text)
            yield text, str(fpath.relative_to(root)), name
        except OSError:
            continue


# ── Indexado ──────────────────────────────────────────────────────────────────

def index(sources: Optional[list[str]] = None, force: bool = False) -> dict:
    """
    Clona (o actualiza) los repositorios y los indexa en ChromaDB.

    sources: lista de nombres a indexar ("hacktricks", "payloadsallthethings").
             None = todos.
    force: re-indexa aunque ya existan chunks.

    Devuelve {"chunks": int, "files": int, "sources": list}.
    """
    selected = [s for s in SOURCES if sources is None or s["name"] in (sources or [])]
    if not selected:
        return {"chunks": 0, "files": 0, "sources": []}

    from smartorch.rag.embedder import embed

    col        = _collection()
    total_chunks = 0
    total_files  = 0
    done_sources = []

    for src in selected:
        ok = _clone_or_pull(src)
        if not ok and not src["dir"].exists():
            logger.warning(f"[SEC-RAG] No se pudo obtener {src['name']}, saltando.")
            continue

        logger.info(f"[SEC-RAG] Indexando {src['name']} ...")
        file_chunks: list[dict] = []

        for text, relpath, sname in _iter_files(src):
            chunks = _chunk_text(text, relpath, sname)
            file_chunks.extend(chunks)
            if chunks:
                total_files += 1

        if not file_chunks:
            continue

        batch_size = 64
        for i in range(0, len(file_chunks), batch_size):
            batch = file_chunks[i : i + batch_size]
            texts = [c["text"] for c in batch]
            try:
                embeddings = embed(texts).tolist()
                col.upsert(
                    ids        = [c["id"] for c in batch],
                    documents  = texts,
                    embeddings = embeddings,
                    metadatas  = [c["metadata"] for c in batch],
                )
            except Exception as e:
                logger.error(f"[SEC-RAG] Error upsert batch {i}: {e}")

        total_chunks += len(file_chunks)
        done_sources.append(src["name"])
        logger.info(f"[SEC-RAG] {src['name']}: {len(file_chunks)} chunks de {total_files} archivos")

    return {"chunks": total_chunks, "files": total_files, "sources": done_sources}


# ── Busqueda ──────────────────────────────────────────────────────────────────

def search(query: str, n: int = 5, source_filter: Optional[str] = None) -> list[dict]:
    """
    Busca chunks relevantes en el RAG de seguridad.
    Devuelve lista de {"text", "file", "source", "score"}.
    """
    col = _collection()
    if col.count() == 0:
        return []

    from smartorch.rag.embedder import embed_one
    q_embed = embed_one(query).tolist()

    kwargs = {}
    if source_filter:
        kwargs["where"] = {"source": source_filter}

    try:
        n_query = min(n, col.count())
        results = col.query(query_embeddings=[q_embed], n_results=n_query, **kwargs)
    except Exception as e:
        logger.error(f"[SEC-RAG] search error: {e}")
        return []

    out = []
    for doc, meta, dist in zip(
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0],
    ):
        out.append({
            "text":   doc,
            "file":   meta.get("file", ""),
            "source": meta.get("source", ""),
            "score":  round(1.0 - dist, 3),
        })
    return out


def format_context(results: list[dict], max_chars: int = 3000) -> str:
    """Formatea resultados del RAG de seguridad para inyectar en el prompt."""
    if not results:
        return ""
    parts = ["[Contexto de seguridad relevante (HackTricks / PayloadsAllTheThings):]"]
    total = 0
    for r in results:
        snippet = r["text"][:600]
        entry   = f"\n--- {r['source']}/{r['file']} (score={r['score']}) ---\n{snippet}"
        if total + len(entry) > max_chars:
            break
        parts.append(entry)
        total += len(entry)
    return "\n".join(parts)
