import unittest

from smartorch.agent.agent_context import is_action, wants_edits

QUESTIONS = (
    '¿Dónde se configura el correo?',
    '¿Qué hace el comando build?',
    '¿Cómo se ejecutan las pruebas?',
    '¿Cuál es la dirección de correo de soporte?',
    '¿Qué significa este error de la terminal?',
    '¿Quién edita los precios?',
    '¿Dónde está el código que crea usuarios?',
    '¿En qué archivo se cambia el idioma?',
    'Dónde se ejecuta la migración',
    'que hace el comando deploy',
    'por que falla el build',
    '¿Por qué fallan las pruebas?',
    '¿Cómo agrego un test?',
    'Explícame el código que crea usuarios',
    'dime qué comando compila el proyecto',
    '¿Me puedes explicar cómo se ejecuta la migración?',
    '¿Hay algún comando para compilar?',
    '¿Se ejecutan las pruebas en el CI?',
    'What does the build command do?',
    'Where is the user created and updated?',
    'How do I run the tests?',
    'Which file adds the address?',
    'Hola, ¿dónde se crea la base de datos?',
    '¿Con qué comando se lanza el servidor?',
    '¿Qué cambió en app.py?',
    '¿Qué archivo implementa el login?',
    'oye que hace el script de deploy',
    'El correo no llega. ¿Dónde se configura?',
    '¿Sabes quién borra los archivos temporales?',
    'Archivo `app.py` (python):\n```python\ndef crea():\n    pass\n```\n\n¿Qué hace esto?',
)
REQUESTS = (
    'arregla el bug',
    '¿Puedes arreglar el bug de calc.py?',
    '¿Me agregas un test?',
    '¿Podrías cambiar el color a azul?',
    '¿Por qué falla el test? Arréglalo',
    '¿Dónde está el bug? corrígelo',
    'por que falla el build? arreglalo',
    '¿Qué falla en calc.py y cómo lo arreglas? Hazlo',
    '¿Qué tal si agregas un test?',
    '¿Por qué no agregas un test?',
    '¿Se puede cambiar el puerto a 8080?',
    'Cuando guardo se borra el archivo, arregla eso',
    'Como el test falla, corrige la función',
    'donde dice total cambia a subtotal',
    'Donde se usa calc_total cambia a compute_total',
    'Explícame el bug y corrígelo',
    'explica el error y arregla el código',
    'revisa por qué falla',
    'corre los tests',
    'ejecuta pytest',
    'verifica que compile',
    '¿Qué te parece si renombramos calc_total?',
    'Quiero que el botón sea azul, cámbialo en app.py',
    'pon el botón azul en app.py',
    'Can you fix the login?',
    "Why don't you add a test?",
    'Where is the bug? Fix it',
    'Agrega una función power(a, b) a calc.py',
    'slugify no genera bien las URLs y su test falla; arréglalo.',
    'Los tests de este proyecto fallan. Encuentra el bug y arréglalo.',
    'Un test está fallando. Encuentra la causa y corrígela.',
    '¿Qué hace esta función? Agrégale un docstring',
    '¿Dónde se define el IVA? Cambia el valor a 0.08',
    '¿cuál es el bug, lo puedes arreglar?',
    'Archivo `app.py` (python):\n```python\nx = 1 # ¿qué es?\n```\n\nRenombra x a y',
    'que el servidor use el puerto 9000, cambia la config',
    'como hago para que corra? hazlo tu',
    'quien sabe que tiene, arreglalo',
)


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

    def test_a_question_is_not_an_edit_request(self):
        for text in QUESTIONS:
            with self.subTest(text):
                self.assertFalse(wants_edits(text))

    def test_a_request_phrased_as_a_question_is_still_a_request(self):
        for text in REQUESTS:
            with self.subTest(text):
                self.assertTrue(wants_edits(text))

    def test_words_that_only_look_like_a_verb(self):
        for text in ('el correo del cliente', 'el valor correcto', 'the address field'):
            self.assertFalse(is_action(text), text)


if __name__ == "__main__":
    unittest.main()
