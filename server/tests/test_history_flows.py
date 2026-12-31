"""Flujos de uso: detener una respuesta, buscar en el historial, contar tokens y configurar umbrales."""
import uuid

from fastapi.testclient import TestClient

from smartorch.api import server
from smartorch.config import API_KEY
from smartorch.core import history
from smartorch.core.budget import TaskBudget

HEADERS = {"Authorization": f"Bearer {API_KEY}"}


def test_el_mensaje_no_se_duplica_al_terminar_ni_al_reintentar():
    conv = uuid.uuid4().hex[:12]
    history.save_turn(conv, "web", "hola", "")  # al empezar; la respuesta se detiene
    history.save_turn(conv, "web", "hola", "")  # reintento
    history.save_turn(conv, "web", "hola", "respuesta")
    assert [m["role"] for m in history.get_conversation(conv)["messages"]] == ["user", "assistant"]


def test_buscar_comodines_como_texto():
    marca = uuid.uuid4().hex[:8]
    con, sin = marca + "a", marca + "b"
    history.save_turn(con, "web", f"{marca} 50% de_descuento", "")
    history.save_turn(sin, "web", f"{marca} 500 dexdescuento", "")
    for consulta in (f"{marca} 50%", "de_desc"):
        ids = {c["id"] for c in history.list_conversations(500, consulta)}
        assert con in ids and sin not in ids


def test_umbral_fuera_de_rango_se_rechaza():
    client = TestClient(server.app)
    for value in (0, -5, 500):
        r = client.post("/smartorch/cloud-config", json={"offload_ram_pct": value}, headers=HEADERS)
        assert r.status_code == 422


def test_presupuesto_separa_entrada_y_salida():
    budget = TaskBudget(limit=0)
    budget.add(10, 5)
    budget.add(3, 2)
    assert (budget.prompt, budget.completion, budget.spent) == (13, 7, 20)
