import unittest

from smartorch.agent.agent_context import is_action, wants_edits


class AgentContextTests(unittest.TestCase):
    def test_is_action(self):
        self.assertTrue(is_action('corre los tests') is True)
        self.assertTrue(is_action('lanza el servidor') is True)
        self.assertTrue(is_action('verifica que compile') is True)
        self.assertTrue(is_action('revisa por que falla') is True)
        self.assertTrue(is_action('mira el error') is True)
        self.assertTrue(is_action('checa el build') is True)
        self.assertTrue(is_action('arregla el bug') is True)
        self.assertTrue(is_action('ejecuta pytest') is True)
        self.assertFalse(is_action('hola'))
        self.assertFalse(is_action('gracias'))
        self.assertFalse(is_action('que tal'))
        self.assertFalse(is_action(''))

    def test_wants_edits_needs_a_file_and_a_change_verb(self):
        self.assertTrue(wants_edits('pon el boton azul en app.py'))
        self.assertTrue(wants_edits('mejora la validacion en server/api.py'))
        self.assertTrue(wants_edits('arregla el bug'))          # ya es accion
        self.assertFalse(wants_edits('que hace app.py'))        # pregunta
        self.assertFalse(wants_edits('hola'))


if __name__ == "__main__":
    unittest.main()
