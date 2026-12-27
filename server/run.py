#!/usr/bin/env python3
r"""
SmartOrch — Inicia el servidor con todo automático.

Uso:
  python run.py                          # auto-detecta workspace VS Code
  python run.py Z:\CYBERRANGE_V2        # workspace explícito
  python run.py --reindex Z:\proyecto   # fuerza reindexar
  python run.py --no-watch              # sin file watcher
  python run.py --no-rag                # solo TF-IDF, sin embeddings
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from smartorch.serve import main  # noqa: E402

if __name__ == "__main__":
    main()
