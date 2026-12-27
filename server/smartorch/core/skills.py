"""
Sistema de Habilidades (Skills) para SmartOrch.

Descubre y carga habilidades definidas en `.smartorch/skills/`, `.agents/skills/` o `skills/`.
Permite al agente seguir guías paso a paso para tareas complejas.
"""
import logging
import re
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


def _parse_skill_file(filepath: Path) -> Optional[Dict[str, str]]:
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        logger.warning("[SKILLS] _parse_skill_file: %s: %s", type(exc).__name__, exc)
        return None

    name = filepath.parent.name
    description = ""
    content = text

    # Extraer Frontmatter YAML si existe
    fm_match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.DOTALL)
    if fm_match:
        yaml_text, content = fm_match.group(1), fm_match.group(2)
        for line in yaml_text.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                k = k.strip().lower()
                v = v.strip().strip("\"'")
                if k == "name":
                    name = v
                elif k == "description":
                    description = v

    if not description and content:
        first_lines = [l.strip("# ").strip() for l in content.splitlines() if l.strip()]
        if first_lines:
            description = first_lines[0]

    return {
        "name": name,
        "description": description,
        "content": content.strip(),
        "path": str(filepath)
    }


def find_skills(root: str) -> List[Dict[str, str]]:
    """Busca habilidades en las rutas estándar del workspace."""
    root_path = Path(root)
    search_dirs = [
        root_path / ".smartorch" / "skills",
        root_path / ".agents" / "skills",
        root_path / "skills",
    ]
    skills = []
    seen = set()

    for s_dir in search_dirs:
        if s_dir.is_dir():
            for child in s_dir.iterdir():
                if child.is_dir():
                    skill_file = child / "SKILL.md"
                    if skill_file.is_file() and child.name not in seen:
                        parsed = _parse_skill_file(skill_file)
                        if parsed:
                            skills.append(parsed)
                            seen.add(child.name)
    return skills


def format_skills_for_prompt(skills: List[Dict[str, str]], user_prompt: str = "") -> str:
    """Devuelve las habilidades formateadas para el contexto del modelo."""
    if not skills:
        return ""

    low_prompt = user_prompt.lower()
    relevant = []
    for s in skills:
        # Si la consulta menciona el nombre o descripción de la habilidad
        if not user_prompt or s["name"].lower() in low_prompt or any(w in low_prompt for w in s["description"].lower().split() if len(w) > 3):
            relevant.append(s)

    if not relevant:
        relevant = skills  # Mostrar todas si no hay filtro claro

    lines = ["Habilidades (Skills) disponibles en el proyecto:"]
    for s in relevant:
        lines.append(f"\n--- SKILL: {s['name']} ---")
        lines.append(f"Descripción: {s['description']}")
        lines.append("Instrucciones:")
        lines.append(s["content"])
    return "\n".join(lines)
