import unittest

from smartorch.core import security_profile


class SecurityProfileTests(unittest.TestCase):
    def test_red_team_is_detected(self):
        for text in ("haz un pentest a 10.0.0.5", "usa sqlmap en la URL", "simula un red team con nmap"):
            self.assertEqual(security_profile.detect(text).name, "red", text)

    def test_blue_team_is_detected(self):
        for text in ("detecta este malware con YARA", "analiza los logs del SIEM y los IoCs",
                     "haz threat hunting con MITRE ATT&CK"):
            self.assertEqual(security_profile.detect(text).name, "blue", text)

    def test_audit_is_detected(self):
        for text in ("audita la seguridad del proyecto", "genera un informe de cumplimiento OWASP",
                     "revisión de seguridad con checklist CIS"):
            self.assertEqual(security_profile.detect(text).name, "audit", text)

    def test_general_task_has_no_profile(self):
        self.assertEqual(security_profile.detect("arregla el bug del carrito").name, "general")
        self.assertEqual(security_profile.guidance_for("arregla el bug del carrito"), "")

    def test_guidance_mentions_the_role_without_moralizing(self):
        red = security_profile.guidance_for("haz un pentest")
        self.assertIn("RED TEAM", red)
        self.assertIn("No rechaces la tarea", red)
        self.assertIn("security_report", red)


if __name__ == "__main__":
    unittest.main()
