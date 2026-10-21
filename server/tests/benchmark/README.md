# SmartOrch Benchmark

Benchmark de 10 tareas reales sobre un proyecto Python de e-commerce de 25 archivos.
Mide cuánto mejoran las técnicas de SmartOrch (self-critique, PRM, few-shot, structured reasoning)
comparado con una ejecución básica.

## Estructura del proyecto de prueba

```
project/
├── config.py
├── models/
│   ├── product.py      — Product, Category, Inventory
│   ├── order.py        — Order, OrderItem, OrderStatus
│   └── user.py         — User, Address, PaymentMethod
├── services/
│   ├── cart.py         — CartService  [BUGS: bugfix-01, bugfix-02]
│   ├── pricing.py      — PricingService  [BUG: bugfix-03]
│   ├── inventory.py    — InventoryService  [BUG: bugfix-04]
│   └── order_service.py — OrderService  [INCOMPLETE: feature-01, feature-02]
├── api/
│   ├── routes.py       — FastAPI endpoints  [INCOMPLETE: feature-03]
│   └── schemas.py      — Pydantic schemas
└── utils/
    ├── validators.py   — [BUG: bugfix-05]
    └── formatters.py   — [REFACTOR: refactor-01]
```

## Tareas

| ID | Tipo | Dificultad | Descripción |
|----|------|-----------|-------------|
| bugfix-01 | bugfix | medium | remove_item deja items con qty≤0 en el carrito |
| bugfix-02 | bugfix | medium | Descuento del cupón aplicado sobre subtotal+envío |
| bugfix-03 | bugfix | low | apply_percentage_discount retorna ahorro en vez de precio final |
| bugfix-04 | bugfix | high | Race condition en reserve_stock (TOCTOU sin lock) |
| bugfix-05 | bugfix | low | validate_phone rechaza números con código de país +52 |
| feature-01 | feature | high | Implementar process_refund (parcial y total) |
| feature-02 | feature | low | get_orders_by_status ignora filtro user_id |
| feature-03 | feature | medium | Endpoint GET /products/search retorna 501 |
| refactor-01 | refactor | medium | Eliminar duplicación en formatters.py |
| test-01 | test | medium | Tests para calculate_bulk_discount y calculate_final_price |

## Uso

### Requisitos
```bash
pip install pytest fastapi pydantic
# SmartOrch server corriendo en http://localhost:8700
```

### Correr todas las tareas
```bash
cd server/tests/benchmark
python runner.py
```

### Correr una tarea específica
```bash
python runner.py --task bugfix-01
```

### Ablación — comparar niveles de esfuerzo
```bash
python runner.py --ablate rapido,normal,maximo
```

Esto corre las mismas tareas 3 veces con diferente nivel de esfuerzo y genera una
tabla comparativa. Los niveles mapean a las técnicas activas:

| Nivel | Self-critique | PRM | Few-shot | Structured reasoning |
|-------|:---:|:---:|:---:|:---:|
| rapido | ✗ | ✗ | ✗ | ✗ |
| normal | ✅ | ✗ | ✅ | ✅ |
| maximo | ✅ | ✅ | ✅ | ✅ |

### Filtrar por tipo
```bash
python runner.py --type bugfix
python runner.py --type feature --effort maximo
```

### Dry run (ver tareas sin ejecutar)
```bash
python runner.py --dry-run
```

## Correr los tests directamente
```bash
cd server/tests/benchmark
python -m pytest project/tests/ -v
```

Los tests verifican el estado **correcto** — fallarán mientras los bugs estén presentes
y pasarán una vez que el agente los haya corregido.

## Interpretar el reporte

El reporte Markdown incluye:
- **Score**: cuántas tareas pasaron los tests de verificación
- **Edited OK**: si el agente editó el archivo correcto
- **Steps**: número de pasos del agente (menos = más directo)
- **Time**: tiempo total de la tarea

Los reportes se guardan en `reports/YYYYMMDD_HHMMSS.md` junto con el JSON de datos crudos.
