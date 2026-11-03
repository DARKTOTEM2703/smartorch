"""Checkpoints persistentes: deshacer los cambios de una tarea incluso tras reiniciar.

Cada run del agente que edita archivos guarda en la carpeta de datos:
  checkpoints/<hash-del-proyecto>/<id>/
    manifest.json   -> archivos originales (blobs) + archivos creados
    orig/<blob>     -> contenido original de cada archivo tocado

`smartorch checkpoints` los lista y `smartorch undo [id]` restaura el más reciente
(o el indicado) y borra solo los archivos que creó el agente.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Optional

from smartorch.core import datadir

KEEP = 20  # checkpoints por proyecto


def _root_dir(root) -> Path:
    key = hashlib.sha1(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:12]
    return Path(datadir.get_data_dir()) / "checkpoints" / key


def _rel(path: Path, root: Path) -> Optional[str]:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return None


def save(root, st) -> Optional[str]:
    """Guarda los originales de lo editado y los archivos creados. Devuelve el id."""
    if st.snapshot_paths is None or not (st.edited or st.created):
        return None
    rootp = Path(root).resolve()
    base = _root_dir(rootp)
    cid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    dest = base / cid
    blobs = dest / "orig"
    blobs.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": cid,
        "root": str(rootp),
        "ts": time.time(),
        "files": [],
        "created": [],
        "edited": sorted(str(e) for e in st.edited),
    }
    created = {str(Path(p).resolve()) for p in st.created}
    for path, data in st.snapshot.items():
        p = Path(path)
        if str(p.resolve()) in created:
            continue
        rel = _rel(p, rootp)
        if not rel:
            continue
        blob = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12] + ".bin"
        (blobs / blob).write_bytes(data)
        manifest["files"].append({"rel": rel, "blob": blob})
    for p in st.created:
        rel = _rel(Path(p), rootp)
        if rel:
            manifest["created"].append(rel)
    (dest / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    _prune(base)
    return cid


def _prune(base: Path) -> None:
    try:
        dirs = sorted((d for d in base.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)
    except OSError:
        return
    for old in dirs[KEEP:]:
        shutil.rmtree(old, ignore_errors=True)


def _manifests(root) -> list[dict]:
    base = _root_dir(root)
    out: list[dict] = []
    if not base.is_dir():
        return out
    for m in sorted(base.glob("*/manifest.json"), reverse=True):
        try:
            data = json.loads(m.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        data["_dir"] = str(m.parent)
        out.append(data)
    return out


def list_all(root) -> list[dict]:
    return _manifests(root)


def undo(root, checkpoint_id: Optional[str] = None) -> dict:
    """Restaura los originales y borra solo los archivos que creó el agente."""
    items = _manifests(root)
    if not items:
        return {"ok": False, "error": "no hay checkpoints para este proyecto"}
    target = items[0] if not checkpoint_id else next((m for m in items if m["id"] == checkpoint_id), None)
    if not target:
        return {"ok": False, "error": f"checkpoint '{checkpoint_id}' no encontrado"}
    if target.get("undone"):
        return {"ok": False, "error": f"el checkpoint {target['id']} ya se deshizo"}
    rootp = Path(target["root"])
    base = Path(target["_dir"])
    restored: list[str] = []
    removed: list[str] = []
    for f in target.get("files", []):
        try:
            data = (base / "orig" / f["blob"]).read_bytes()
        except OSError:
            continue
        dest = rootp / f["rel"]
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            restored.append(f["rel"])
        except OSError:
            continue
    for rel in target.get("created", []):
        p = rootp / rel
        try:
            if p.is_file():
                p.unlink()
                removed.append(rel)
        except OSError:
            pass
    target["undone"] = True
    target["undone_ts"] = time.time()
    clean = {k: v for k, v in target.items() if not k.startswith("_")}
    (base / "manifest.json").write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "id": target["id"], "restored": restored, "removed": removed}
