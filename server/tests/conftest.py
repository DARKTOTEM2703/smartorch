"""
Red de seguridad para toda la suite: los tests crean carpetas temporales con
tempfile.mkdtemp() pero rara vez las borran (no todos registran addCleanup).
Con cientos de corridas acumuladas, %TEMP% termina con miles de carpetas
huerfanas que degradan el sistema de archivos y hacen lentas — a veces por
encima del timeout de los tests del agente — hasta operaciones normales.

Este fixture intercepta tempfile.mkdtemp durante cada test y borra lo creado
al terminar, sin tocar ningun test individual.

Además, la suite usa un SMARTORCH_DATA_DIR temporal: sin esto, los tests
escriben llamadas falsas en ~/.smartorch/failures.jsonl y contaminan la
telemetría real de uso/coste.
"""
import os
import shutil
import tempfile

import pytest

_TEST_DATA_DIR = tempfile.mkdtemp(prefix="smartorch-test-data-")
os.environ["SMARTORCH_DATA_DIR"] = _TEST_DATA_DIR
os.environ["SMARTORCH_TRUSTED_HOSTS"] = "testserver"  # el Host que manda TestClient


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)


@pytest.fixture(autouse=True)
def _cleanup_mkdtemp(monkeypatch):
    created: list[str] = []
    real_mkdtemp = tempfile.mkdtemp

    def tracked(*args, **kwargs):
        path = real_mkdtemp(*args, **kwargs)
        created.append(path)
        return path

    monkeypatch.setattr(tempfile, "mkdtemp", tracked)
    yield
    for path in created:
        shutil.rmtree(path, ignore_errors=True)
