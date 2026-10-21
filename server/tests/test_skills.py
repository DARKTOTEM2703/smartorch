import os
import tempfile
import unittest
from pathlib import Path

from smartorch.core.skills import find_skills, format_skills_for_prompt


class SkillTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="so-skill-test-")
        skill_dir = Path(self.root) / ".smartorch" / "skills" / "deploy"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: deploy\ndescription: Desplegar la app en produccion\n---\nPasos:\n1. run test\n2. build\n",
            encoding="utf-8"
        )

    def test_find_skills(self):
        skills = find_skills(self.root)
        self.assertEqual(len(skills), 1)
        self.assertEqual(skills[0]["name"], "deploy")
        self.assertIn("Desplegar la app", skills[0]["description"])

    def test_format_skills_for_prompt(self):
        skills = find_skills(self.root)
        formatted = format_skills_for_prompt(skills, "desplegar")
        self.assertIn("SKILL: deploy", formatted)
        self.assertIn("Pasos:", formatted)
