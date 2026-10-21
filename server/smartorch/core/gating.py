"""
Compuerta de contexto: decide cuando un mensaje merece RAG y razonamiento
encadenado, y cuando basta una respuesta directa.

Sin esto, un "hola" o "responde solo: listo" recibia fragmentos del proyecto
y un prompt largo, y el modelo contestaba sobre el proyecto en vez de a la pregunta.
"""
import re

MIN_RAG_SCORE = 0.40  # por debajo de esto un fragmento es ruido

_CODE_CUES = re.compile(
    r"```"
    r"|\b\w+\.(?:py|js|ts|tsx|jsx|go|rs|java|c|cpp|cs|rb|php|md|json|ya?ml|toml|html|css|sh|ps1)\b"
    r"|[\\/]\w+[\\/]"
    r"|\b[a-z]+_[a-z_]+\b"
    r"|\w+\(\)"
    r"|traceback|stack ?trace|exception|error:",
    re.IGNORECASE,
)
_CAMEL_CASE = re.compile(r"\b[a-z]+[A-Z][A-Za-z]+\b")
_PROJECT_WORDS = re.compile(
    r"\b(?:proyectos?|projects?|repo(?:sitorios?)?|codebase|workspace|archivos?|files?|carpetas?|folders?"
    r"|directorios?|directory|directories|estructura|[aá]rbol|funci[oó]n(?:es)?|functions?|clases?|class(?:es)?"
    r"|m[eé]todos?|m[oó]dulos?|endpoints?|servidor|server|bugs?|refactor\w*|tests?|commits?|imports?|variables?"
    r"|build|c[oó]digo|code|dependencias|dependencies)\b",
    re.IGNORECASE,
)
_CHITCHAT = re.compile(
    r"^\s*(?:hola|hey|buenas|buenos d[ií]as|gracias|ok|vale|listo|perfecto|adi[oó]s|chao|responde|di|dime"
    r"|cu[eé]ntame|qu[eé] tal|c[oó]mo est[aá]s)\b",
    re.IGNORECASE,
)


def _has_cues(text: str) -> bool:
    return bool(_CODE_CUES.search(text) or _CAMEL_CASE.search(text) or _PROJECT_WORDS.search(text))


def wants_project_context(text: str) -> bool:
    """True si conviene inyectar fragmentos del proyecto (RAG)."""
    t = (text or "").strip()
    if len(t) < 10:
        return False
    if _has_cues(t):
        return True
    if _CHITCHAT.match(t):
        return False
    return len(t) >= 80


def is_trivial(text: str) -> bool:
    """True para saludos y pedidos cortos que no necesitan el prompt de razonamiento."""
    t = (text or "").strip()
    if len(t) < 10:
        return True
    if _has_cues(t):
        return False
    return bool(_CHITCHAT.match(t)) or len(t) < 40


# Un saludo que puede ir seguido de puntuación («hola!!»), pero no de contenido.
_CASUAL = re.compile(
    r"(?:hola|hey|holi|buenas|buenos d[ií]as|buenas tardes|buenas noches|saludos"
    r"|gracias|thx|thanks|ok|vale|listo|perfecto|perfect|adi[oó]s|chao|bye|genial|excelente"
    r"|qu[eé] tal|c[oó]mo est[aá]s|cu[eé]ntame|dime)\b[\s!?.,…]*",
    re.IGNORECASE,
)


def is_casual(text: str) -> bool:
    """True si el mensaje es SOLO un saludo o una palabra suelta.

    A diferencia de is_trivial (que sirve para no gastar RAG en frases cortas), este
    exige que el mensaje entero sea casual: «hola, ¿qué hago con el servidor?» no lo es.
    Un mensaje casual no merece el mapa del proyecto en el system prompt: con ese
    contexto un modelo chico contesta sobre el proyecto en vez de sobre el saludo.
    """
    t = (text or "").strip()
    if _has_cues(t):
        return False
    if len(t) < 10:
        return True
    return bool(_CASUAL.fullmatch(t))


MINIMAL_SYSTEM = (
    "Eres SmartOrch, un asistente de programación local. "
    "Responde de forma breve y directa, en el idioma del usuario, "
    "y sigue exactamente lo que se te pide."
)
