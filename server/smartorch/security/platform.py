"""Auditoría pasiva de plataformas web: HTTP, cabeceras, TLS y DNS.

No explota nada ni envía payloads: solo consulta lo que el servidor publica.
Los escaneos activos (nuclei, nmap, sqlmap…) viven en el modo pentest y
requieren autorización explícita.

Bloquea destinos link-local (169.254.0.0/16), típicos de metadata clouds,
para que un prompt malicioso no pueda leer credenciales del entorno.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

SECURITY_HEADERS = {
    "strict-transport-security": "HSTS",
    "content-security-policy": "CSP",
    "x-frame-options": "X-Frame-Options",
    "x-content-type-options": "X-Content-Type-Options",
    "referrer-policy": "Referrer-Policy",
    "permissions-policy": "Permissions-Policy",
    "cross-origin-opener-policy": "COOP",
    "cross-origin-resource-policy": "CORP",
}

_BLOCKED_HOSTS = {"metadata.google.internal", "metadata", "instance-data"}


def _ssl_context() -> ssl.SSLContext:
    """Contexto TLS con las CA de certifi si está disponible (Windows suele no traerlas)."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception as exc:
        logger.debug("[PLATFORM] _ssl_context: %s: %s", type(exc).__name__, exc)
        return ssl.create_default_context()


def _target(url: str) -> tuple[str, str, int]:
    raw = (url or "").strip()
    if not raw:
        raise ValueError("Falta la URL")
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("URL inválida: usa http:// o https://")
    host = parsed.hostname
    if host.lower() in _BLOCKED_HOSTS:
        raise ValueError("Destino de metadata cloud bloqueado")
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        infos = []
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if ip.is_link_local:
            raise ValueError(f"Destino link-local bloqueado ({ip}); no se consultan metadatos cloud")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return raw, host, port


def _read_extra(base: str, path: str, timeout: int) -> dict:
    try:
        req = urllib.request.Request(base + path, headers={"User-Agent": "SmartOrch-Audit/1.0"})
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            body = resp.read(2048)
            return {"status": resp.status, "bytes": len(body)}
    except urllib.error.HTTPError as e:
        return {"status": e.code}
    except Exception as e:
        return {"error": str(e)}


def http_audit(url: str, timeout: int = 15) -> dict:
    """Consulta una URL y evalúa cabeceras de seguridad, cookies y metadatos públicos."""
    target, host, port = _target(url)
    req = urllib.request.Request(target, headers={"User-Agent": "SmartOrch-Audit/1.0"})
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            status, final = resp.status, resp.geturl()
            header_items = list(resp.headers.items())
            set_cookies = resp.headers.get_all("Set-Cookie") or []
    except urllib.error.HTTPError as e:
        status, final = e.code, (e.geturl() or target)
        header_items = list((e.headers or {}).items())
        set_cookies = (e.headers.get_all("Set-Cookie") if e.headers else None) or []
    except Exception as e:
        return {"url": target, "error": str(e)}

    lower = {str(k).lower(): str(v) for k, v in header_items}
    missing = [label for header, label in SECURITY_HEADERS.items() if header not in lower]
    cookies = []
    for raw_cookie in set_cookies:
        flags = [flag for flag in ("secure", "httponly", "samesite") if flag in raw_cookie.lower()]
        cookies.append({"name": raw_cookie.split("=", 1)[0].strip()[:60], "flags": flags})

    parsed_final = urlparse(final)
    base = f"{parsed_final.scheme or 'https'}://{parsed_final.netloc}"
    extras = {
        "/.well-known/security.txt": _read_extra(base, "/.well-known/security.txt", min(timeout, 8)),
        "/robots.txt": _read_extra(base, "/robots.txt", min(timeout, 8)),
    }

    return {
        "url": target,
        "final_url": final,
        "status": status,
        "server": lower.get("server", ""),
        "powered_by": lower.get("x-powered-by", ""),
        "content_type": lower.get("content-type", ""),
        "headers": lower,
        "missing_security_headers": missing,
        "cookies": cookies,
        "extras": extras,
        "elapsed_ms": round((time.time() - started) * 1000),
    }


def tls_audit(host: str, port: int = 443, timeout: int = 10) -> dict:
    """Informe del certificado TLS y del protocolo negociado."""
    if not host:
        raise ValueError("Falta el host")
    result: dict = {"host": host, "port": port}
    for verify in (True, False):
        context = _ssl_context() if verify else ssl.create_default_context()
        if not verify:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        try:
            with socket.create_connection((host, port), timeout=timeout) as sock:
                with context.wrap_socket(sock, server_hostname=host) as tls:
                    cert = tls.getpeercert() or {}
                    result.update({
                        "verified": verify,
                        "protocol": tls.version(),
                        "cipher": (tls.cipher() or ("", "", ""))[0],
                        "subject": dict(x[0] for x in cert.get("subject", ())),
                        "issuer": dict(x[0] for x in cert.get("issuer", ())),
                        "san": [v for k, v in cert.get("subjectAltName", ()) if k == "DNS"][:20],
                        "not_after": cert.get("notAfter", ""),
                    })
            break
        except ssl.SSLCertVerificationError as e:
            result["verification_error"] = str(e)
            continue
        except Exception as e:
            result["error"] = str(e)
            break
    not_after = result.get("not_after")
    if not_after:
        try:
            expires = ssl.cert_time_to_seconds(not_after)
            result["expires_in_days"] = round((expires - time.time()) / 86400, 1)
            result["expires_at"] = datetime.fromtimestamp(expires, timezone.utc).isoformat()
        except ValueError:
            pass
    return result


def dns_audit(host: str) -> dict:
    """Direcciones A/AAAA y PTR del host."""
    if not host:
        raise ValueError("Falta el host")
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as e:
        return {"host": host, "error": str(e)}
    addresses = sorted({info[4][0] for info in infos})
    ptr = ""
    try:
        ptr = socket.gethostbyaddr(addresses[0])[0] if addresses else ""
    except OSError:
        pass
    return {"host": host, "addresses": addresses, "ptr": ptr}


def platform_audit(url: str) -> dict:
    """Auditoría pasiva completa: HTTP + TLS + DNS."""
    report: dict = {"url": url}
    try:
        http = http_audit(url)
        report["http"] = http
    except ValueError as e:
        return {"url": url, "error": str(e)}
    host = urlparse(report["http"].get("final_url") or url).hostname or ""
    if host:
        report["dns"] = dns_audit(host)
        if (urlparse(report["http"].get("final_url") or url).scheme == "https"):
            report["tls"] = tls_audit(host)
    return report


def format_report(report: dict) -> str:
    """Resumen compacto para el agente (no vuelca cabeceras enteras)."""
    if report.get("error"):
        return f"Auditoría de plataforma: error — {report['error']}"

    http = report.get("http") or {}
    tls = report.get("tls") or {}
    dns = report.get("dns") or {}
    lines = [f"Auditoría de plataforma: {report.get('url', '')}"]
    if http.get("error"):
        lines.append(f"HTTP: error — {http['error']}")
    else:
        lines.append(f"HTTP {http.get('status')} -> {http.get('final_url')} ({http.get('elapsed_ms')} ms)")
        if http.get("server"):
            lines.append(f"Servidor: {http['server']}" + (f" | {http['powered_by']}" if http.get("powered_by") else ""))
        missing = http.get("missing_security_headers") or []
        lines.append("Cabeceras de seguridad: " + (("faltan " + ", ".join(missing)) if missing else "todas presentes"))
        cookies = http.get("cookies") or []
        if cookies:
            summary = ", ".join(f"{c['name']}[{'+'.join(c['flags']) or 'sin flags'}]" for c in cookies[:6])
            lines.append(f"Cookies ({len(cookies)}): {summary}")
        extras = http.get("extras") or {}
        if extras:
            status = " | ".join(f"{path}={info.get('status', info.get('error', '?'))}" for path, info in extras.items())
            lines.append(f"Public: {status}")

    if tls.get("error"):
        lines.append(f"TLS: error — {tls['error']}")
    elif tls:
        issuer = (tls.get("issuer") or {}).get("organizationName") or (tls.get("issuer") or {}).get("commonName") or "?"
        days = tls.get("expires_in_days")
        lines.append(
            f"TLS: {tls.get('protocol', '?')} | verificado={tls.get('verified')} | emisor={issuer}"
            + (f" | vence en {days} días" if days is not None else "")
            + (f" | {tls['verification_error']}" if tls.get("verification_error") else "")
        )

    if dns.get("error"):
        lines.append(f"DNS: error — {dns['error']}")
    elif dns:
        lines.append(f"DNS: {', '.join(dns.get('addresses') or []) or 'sin direcciones'}"
                     + (f" | PTR {dns['ptr']}" if dns.get("ptr") else ""))

    return "\n".join(lines)
