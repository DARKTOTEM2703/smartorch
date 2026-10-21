"""Análisis básico de archivos binarios — sin dependencias externas."""
import math
from pathlib import Path

_MAGIC = [
    (b"MZ",                    "PE (Windows executable)"),
    (b"\x7fELF",               "ELF (Linux executable/shared lib)"),
    (b"\xfe\xed\xfa\xce",     "Mach-O 32-bit (macOS)"),
    (b"\xfe\xed\xfa\xcf",     "Mach-O 64-bit (macOS)"),
    (b"\xca\xfe\xba\xbe",     "Mach-O Fat Binary (macOS)"),
    (b"PK\x03\x04",           "ZIP / JAR / APK / DOCX"),
    (b"\x89PNG\r\n\x1a\n",    "PNG image"),
    (b"\xff\xd8\xff",         "JPEG image"),
    (b"GIF8",                  "GIF image"),
    (b"%PDF",                  "PDF document"),
    (b"#!/",                   "Script (shebang)"),
    (b"\x1f\x8b",             "GZIP compressed"),
    (b"BZh",                   "BZIP2 compressed"),
    (b"\xfd7zXZ",             "XZ compressed"),
    (b"Rar!\x1a\x07",         "RAR archive"),
]


def file_info(path: str) -> dict:
    p = Path(path)
    if not p.is_file():
        return {"error": f"No es un archivo: {path}"}
    size = p.stat().st_size
    try:
        data = p.read_bytes()
    except (OSError, PermissionError) as e:
        return {"error": str(e)}

    file_type = "Unknown / data"
    for magic, name in _MAGIC:
        if data[:len(magic)] == magic:
            file_type = name
            break

    entropy = _shannon_entropy(data[:65536])

    try:
        data[:8192].decode("utf-8")
        is_binary = False
    except UnicodeDecodeError:
        is_binary = True

    return {
        "path": str(path),
        "size": size,
        "size_human": _human_size(size),
        "file_type": file_type,
        "entropy": round(entropy, 3),
        "entropy_note": _entropy_note(entropy),
        "magic_hex": data[:8].hex() if data else "",
        "is_binary": is_binary,
    }


def extract_strings(path: str, min_length: int = 6, max_strings: int = 500) -> list[str]:
    """Extrae strings ASCII y UTF-16LE de un binario (Python puro)."""
    p = Path(path)
    try:
        data = p.read_bytes()
    except (OSError, PermissionError):
        return []

    results: list[str] = []

    # ASCII strings
    current: list[str] = []
    for byte in data:
        if 0x20 <= byte < 0x7f:
            current.append(chr(byte))
        else:
            if len(current) >= min_length:
                results.append("".join(current))
            current = []
    if len(current) >= min_length:
        results.append("".join(current))

    # UTF-16LE strings
    current = []
    i = 0
    while i < len(data) - 1:
        word = data[i] | (data[i + 1] << 8)
        if 0x20 <= word < 0x7f:
            current.append(chr(word))
            i += 2
        else:
            if len(current) >= min_length:
                s = "".join(current)
                if s not in results:
                    results.append(s)
            current = []
            i += 1

    return results[:max_strings]


def _shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    freq = [0] * 256
    for b in data:
        freq[b] += 1
    n = len(data)
    return -sum((f / n) * math.log2(f / n) for f in freq if f > 0)


def _entropy_note(e: float) -> str:
    if e < 3.5:
        return "baja (texto plano o datos simples)"
    if e < 6.0:
        return "media (datos estructurados)"
    if e < 7.2:
        return "alta (posiblemente comprimido)"
    return "muy alta (posiblemente cifrado o empaquetado)"


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n //= 1024
    return f"{n:.1f} TB"


def format_info(info: dict, strings: list[str] | None = None) -> str:
    if "error" in info:
        return f"[Binary] Error: {info['error']}"
    lines = [
        f"[Binary] {info['path']}",
        f"  Tipo: {info['file_type']}",
        f"  Tamaño: {info['size_human']}",
        f"  Entropía: {info['entropy']} — {info['entropy_note']}",
        f"  Magic: {info['magic_hex']}",
    ]
    if strings:
        lines.append(f"  Strings ({len(strings)} extraídas):")
        for s in strings[:15]:
            lines.append(f"    {s}")
        if len(strings) > 15:
            lines.append(f"    ... y {len(strings) - 15} más.")
    return "\n".join(lines)
