"""
Compressor — compactación progresiva de contexto como Claude Code.

Estrategia:
  1. Si el historial supera el umbral, resumir los turnos viejos con el LLM
  2. El resumen reemplaza esos turnos como mensaje de sistema
  3. Se mantienen los últimos N turnos intactos
  4. Si el resumen sigue siendo largo, truncar solo como último recurso

El compressor usa chat_text() (no generate()) para que el system prompt
del resumen se aplique correctamente al LLM.
"""
import logging
from smartorch.config import COMPRESS_THRESHOLD, MAX_CONTEXT_CHARS, MAX_TOKENS_OUT, MODEL_CONTEXT_CHARS, MODELS, NUM_CTX

logger = logging.getLogger(__name__)

RAG_MARK = "[CONTEXTO DEL PROYECTO"  # así empieza el bloque de código que se añade a la pregunta

# Cuántos turnos recientes conservar intactos (un turno = user + assistant)
_KEEP_TURNS = 3


def total_chars(messages: list[dict]) -> int:
    return sum(len(m.get("content", "")) for m in messages)


def _summarize(turns_to_compress: list[dict], model: str) -> str:
    """
    Llama al LLM para resumir turnos viejos.
    Usa chat() con system prompt para maximizar calidad del resumen.
    """
    from smartorch.core.ollama_client import chat_text

    history_lines = []
    for m in turns_to_compress:
        role = m.get("role", "")
        if role == "system":
            continue  # no resumir system prompts internos
        content = m.get("content", "")
        # Quitar bloques RAG para no inflar el resumen
        content = content.split(RAG_MARK)[0].strip()
        if content:
            history_lines.append(f"{role.upper()}: {content[:600]}")

    if not history_lines:
        return ""

    history_text = "\n\n".join(history_lines)

    msgs = [
        {
            "role": "system",
            "content": (
                "Eres un compressor de contexto de conversación. "
                "Tu único trabajo es resumir de forma densa y precisa. "
                "Formato: párrafo continuo, máximo 180 palabras. "
                "Conserva: decisiones tomadas, código clave, variables importantes, "
                "errores encontrados, archivos mencionados. "
                "Descarta: saludos, confirmaciones triviales, repeticiones."
            ),
        },
        {
            "role": "user",
            "content": f"Resume esta conversación anterior:\n\n{history_text}\n\nRESUMEN:",
        },
    ]

    try:
        summary = chat_text(
            model=model,
            messages=msgs,
            temperature=0.1,
            max_tokens=300,
        )
        logger.info(f"[COMPRESS] Resumen generado: {len(summary)} chars (de {len(history_text)} chars)")
        return summary.strip()
    except Exception as e:
        logger.warning(f"[COMPRESS] Resumen falló: {e}")
        # Fallback: extracto denso sin LLM
        lines = [l for l in history_lines if len(l) > 20]
        return " | ".join(l[:120] for l in lines[:6])


def compress_history(messages: list[dict], model: str | None = None, threshold: int | None = None) -> list[dict]:
    """
    Compacta el historial si supera el umbral (COMPRESS_THRESHOLD por defecto).
    Equivalente a lo que Claude Code llama 'context compaction'.
    """
    limit = threshold if threshold is not None else COMPRESS_THRESHOLD
    if total_chars(messages) <= limit:
        return messages

    compress_model = model or MODELS.get("compress", MODELS.get("chat", "hermes3:8b"))

    # Separar mensajes de sistema (CoT/Expert) de la conversación
    system_msgs = [m for m in messages if m.get("role") == "system"]
    conv_msgs   = [m for m in messages if m.get("role") != "system"]

    # Mantener los últimos _KEEP_TURNS * 2 mensajes intactos
    keep_n      = _KEEP_TURNS * 2
    keep_recent = conv_msgs[-keep_n:] if len(conv_msgs) > keep_n else conv_msgs
    to_compress = conv_msgs[:-keep_n]  if len(conv_msgs) > keep_n else []

    if not to_compress:
        # Nada que comprimir — truncar el más largo como último recurso
        return _hard_truncate(messages, limit)

    summary_text = _summarize(to_compress, compress_model)

    if summary_text:
        summary_msg = {
            "role":    "system",
            "content": f"[COMPACTACIÓN — conversación anterior resumida]\n{summary_text}",
        }
        compacted = system_msgs + [summary_msg] + keep_recent
    else:
        compacted = system_msgs + keep_recent

    logger.info(
        f"[COMPRESS] {total_chars(messages)} → {total_chars(compacted)} chars "
        f"({len(to_compress)} msgs comprimidos en resumen)"
    )
    return compacted


def fit_context(messages: list[dict], max_chars: int | None = None, model: str | None = None) -> list[dict]:
    """
    Punto de entrada principal.
    Asegura que el contexto cabe en max_chars, usando compresión LLM primero
    y truncación solo como último recurso.

    Si no se pasa max_chars, usa el límite del modelo específico
    (qwen2.5-coder:7b tiene 32k → 20k chars; hermes3:8b → 6k chars).
    """
    cloud_tokens = 0
    threshold = None
    if max_chars is None:
        # Cloud: presupuesto del proveedor activo (64k–128k tokens), no el num_ctx local.
        from smartorch.core import providers
        cloud_tokens = providers.active_context_window() or 0
        if cloud_tokens:
            max_chars = threshold = int(cloud_tokens * 3.2 * 0.7)
        elif model:
            # Buscar por prefijo del modelo
            base = model.split(":")[0] + ":" + model.split(":")[1] if ":" in model else model
            max_chars = MODEL_CONTEXT_CHARS.get(base, MAX_CONTEXT_CHARS)
        else:
            max_chars = MAX_CONTEXT_CHARS
        if not cloud_tokens:
            # Lo que exceda num_ctx lo descarta Ollama en silencio: recortar aquí, dejando sitio a la respuesta.
            max_chars = min(max_chars, int((NUM_CTX - MAX_TOKENS_OUT) * 3.2))
            threshold = min(COMPRESS_THRESHOLD, max_chars)

    # Paso 1: compresión por resumen LLM si supera el umbral
    messages = compress_history(messages, threshold=threshold)

    # Paso 2: si sigue siendo largo, truncar contenido de mensajes viejos
    if total_chars(messages) > max_chars:
        messages = _hard_truncate(messages, max_chars)

    return messages


_CUT_MARK = "\n[... compactado ...]\n"
_MIN_KEEP = 200


def _shorten(text: str, size: int) -> str:
    """Conserva el principio y el final: en un mensaje pegado, la petición suele ir en uno de los dos."""
    room = max(size - len(_CUT_MARK), 0)
    head = room * 2 // 3
    return text[:head] + _CUT_MARK + text[len(text) - (room - head):]


def _hard_truncate(messages: list[dict], max_chars: int = MAX_CONTEXT_CHARS) -> list[dict]:
    """Último recurso: recorta los mensajes más largos hasta que quepan; el último, solo si no basta con los demás."""
    messages = list(messages)
    for candidates in (range(len(messages) - 1), range(len(messages))):
        while (excess := total_chars(messages) - max_chars) > 0:
            longest = max(candidates, key=lambda i: len(messages[i].get("content", "")), default=None)
            size = len(messages[longest].get("content", "")) if longest is not None else 0
            if size <= _MIN_KEEP:  # nada más que recortar aquí
                break
            # cada vuelta reduce al menos a la mitad o lo que sobra: siempre termina
            target = max(size - excess, size // 2, _MIN_KEEP)
            messages[longest] = {**messages[longest], "content": _shorten(messages[longest]["content"], target)}
    return messages
