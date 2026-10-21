"""
InventoryService — gestion de stock y reservas.

BUG PLANTADO (para benchmark):
  reserve_stock: la verificacion y el decremento no son atomicos.
  Entre el check `inv.available >= quantity` y el `inv.reserved += quantity`,
  otra hebra puede haber reservado el mismo stock. Falta threading.Lock.

  El test lo detecta lanzando 20 hilos concurrentes que reservan 1 unidad
  de un producto con stock=10; sin lock, se reservan mas de 10.
"""
import threading
from typing import Optional

from ..models.product import Product, Inventory, Category
from ..config import config


class InventoryService:
    def __init__(self):
        self._inventory: dict[str, Inventory] = {}
        self._products: dict[str, Product] = {}
        # BUG: _lock exists but is NOT used in reserve_stock
        self._lock = threading.Lock()

    # ── Products ──────────────────────────────────────────────────────────

    def add_product(self, product: Product, initial_stock: int = 0) -> None:
        self._products[product.id] = product
        self._inventory[product.id] = Inventory(product_id=product.id, stock=initial_stock)

    def get_product(self, product_id: str) -> Optional[Product]:
        return self._products.get(product_id)

    def search_products(self, query: str, category: Optional[Category] = None) -> list[Product]:
        results = [p for p in self._products.values() if p.matches_search(query)]
        if category:
            results = [p for p in results if p.category == category]
        return results

    # ── Stock ─────────────────────────────────────────────────────────────

    def get_stock(self, product_id: str) -> Optional[Inventory]:
        return self._inventory.get(product_id)

    def restock(self, product_id: str, quantity: int) -> bool:
        inv = self._inventory.get(product_id)
        if inv is None:
            return False
        with self._lock:
            inv.stock += quantity
        return True

    def reserve_stock(self, product_id: str, quantity: int) -> bool:
        """Reserve stock for an order. Returns True if reservation succeeded.

        BUG: check and increment are not atomic — missing `with self._lock`.
        Two concurrent calls can both pass the `available >= quantity` check
        before either has incremented `reserved`, leading to over-reservation.
        """
        inv = self._inventory.get(product_id)
        if inv is None:
            return False
        # BUG: should be `with self._lock:` wrapping both lines below
        if inv.available < quantity:
            return False
        inv.reserved += quantity  # not atomic with the check above
        return True

    def release_reservation(self, product_id: str, quantity: int) -> bool:
        inv = self._inventory.get(product_id)
        if inv is None:
            return False
        with self._lock:
            inv.reserved = max(0, inv.reserved - quantity)
        return True

    def commit_sale(self, product_id: str, quantity: int) -> bool:
        """Confirm a sale: decrement stock and release the reservation."""
        inv = self._inventory.get(product_id)
        if inv is None:
            return False
        with self._lock:
            if inv.stock < quantity:
                return False
            inv.stock -= quantity
            inv.reserved = max(0, inv.reserved - quantity)
        return True

    def get_low_stock_products(self) -> list[tuple[Product, Inventory]]:
        result = []
        for product_id, inv in self._inventory.items():
            if inv.is_low_stock(config.low_stock_threshold):
                product = self._products.get(product_id)
                if product:
                    result.append((product, inv))
        return result
