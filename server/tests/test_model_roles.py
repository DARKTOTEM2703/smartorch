import unittest

from smartorch.core import model_roles


class ModelRolesTests(unittest.TestCase):
    DEEPSEEK = {"model": "deepseek-flash"}

    def test_deepseek_uses_flash_for_normal_and_fast_efforts(self):
        for effort in ("rapido", "normal", "", "medium"):
            self.assertEqual(
                model_roles.choose_model("deepseek", self.DEEPSEEK, effort),
                "deepseek-flash",
                effort,
            )

    def test_deepseek_uses_pro_only_at_maximum_effort(self):
        for effort in ("maximo", "máximo", "max", "high"):
            self.assertEqual(
                model_roles.choose_model("deepseek", self.DEEPSEEK, effort),
                "deepseek-v4-pro",
                effort,
            )

    def test_user_roles_override_the_defaults(self):
        entry = {
            "model": "",
            "model_roles": {"fast": "mi-modelo-rapido", "deep": "mi-modelo-profundo"},
        }
        self.assertEqual(model_roles.choose_model("deepseek", entry, "normal"), "mi-modelo-rapido")
        self.assertEqual(model_roles.choose_model("deepseek", entry, "maximo"), "mi-modelo-profundo")

    def test_provider_without_roles_keeps_its_model(self):
        self.assertEqual(model_roles.choose_model("openrouter", {"model": "vendor/model"}, "maximo"),
                         "vendor/model")
        self.assertEqual(model_roles.choose_model("openrouter", {"model": "vendor/model"}, "rapido"),
                         "vendor/model")
        self.assertEqual(model_roles.choose_model("openrouter", {}, "maximo"), "")

    def test_manual_model_choice_is_respected(self):
        # Si el usuario elige Pro (o un modelo raro), no se le cambia por debajo.
        self.assertEqual(model_roles.choose_model(
            "deepseek", {"model": "deepseek-v4-pro"}, "normal"), "deepseek-v4-pro")
        self.assertEqual(model_roles.choose_model(
            "deepseek", {"model": "deepseek-v4-pro-0813"}, "maximo"), "deepseek-v4-pro-0813")

    def test_empty_model_uses_the_roles(self):
        self.assertEqual(model_roles.choose_model("deepseek", {"model": ""}, "normal"),
                         "deepseek-flash")
        self.assertEqual(model_roles.choose_model("deepseek", {}, "maximo"),
                         "deepseek-v4-pro")

    def test_role_override_forces_deep_or_fast(self):
        token = model_roles.set_role("fast")
        try:
            self.assertEqual(model_roles.choose_model("deepseek", self.DEEPSEEK, "maximo"),
                             "deepseek-flash")
        finally:
            model_roles.reset_role(token)
        token = model_roles.set_role("deep")
        try:
            self.assertEqual(model_roles.choose_model("deepseek", self.DEEPSEEK, "rapido"),
                             "deepseek-v4-pro")
        finally:
            model_roles.reset_role(token)


if __name__ == "__main__":
    unittest.main()
