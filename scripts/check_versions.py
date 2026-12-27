"""Comprueba que la documentación diga las mismas versiones que el código. Lo corre el CI.

La versión del servidor manda desde `server/pyproject.toml` y la de la extensión desde `extension/package.json`:
pueden ser distintas entre sí, pero cada una debe aparecer igual en todos lados.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def mismatches(root: Path = ROOT) -> list[str]:
    def text(path: str) -> str:
        return (root / path).read_text(encoding="utf-8")

    def find(path: str, pattern: str) -> str:
        match = re.search(pattern, text(path), re.MULTILINE)
        return match.group(1) if match else "(no aparece)"

    server = find("server/pyproject.toml", r'^version = "([^"]+)"')
    extension = json.loads(text("extension/package.json"))["version"]
    lock = json.loads(text("extension/package-lock.json"))
    both = r"servidor `([^`]+)` · extensión"
    ext = r"extensión VS Code `([^`]+)`"
    checks = [
        ("server/smartorch/__init__.py", server, find("server/smartorch/__init__.py", r'^__version__ = "([^"]+)"')),
        ("server/README.md", server, find("server/README.md", r"^\*\*Versión del servidor\*\*: (\S+)")),
        ("README.md (servidor)", server, find("README.md", both)),
        ("server/ROADMAP.md (servidor)", server, find("server/ROADMAP.md", both)),
        ("CHANGELOG.md", server, find("CHANGELOG.md", r"^## \[(\d[^\]]*)\]")),
        ("README.md (extensión)", extension, find("README.md", ext)),
        ("server/ROADMAP.md (extensión)", extension, find("server/ROADMAP.md", ext)),
        ("extension/README.md", extension, find("extension/README.md", r"^\*\*Versión\*\*: (\S+)")),
        ("extension/CHANGELOG.md", extension, find("extension/CHANGELOG.md", r"^## \[(\d[^\]]*)\]")),
        ("extension/package-lock.json", extension, lock["version"]),
        ("extension/package-lock.json (packages)", extension, lock["packages"][""]["version"]),
    ]
    return [f"{where}: dice {found}, debería decir {expected}" for where, expected, found in checks if found != expected]


if __name__ == "__main__":
    errors = mismatches()
    print("\n".join(errors) or "Versiones sincronizadas")
    sys.exit(bool(errors))
