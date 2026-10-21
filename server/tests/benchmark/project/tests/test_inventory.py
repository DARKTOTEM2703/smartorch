"""Tests for InventoryService — verifies bugfix-04 (TOCTOU in reserve_stock)."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import threading
from decimal import Decimal
import pytest
from project.services.inventory import InventoryService
from project.models.product import Product, Category


@pytest.fixture
def svc():
    return InventoryService()


@pytest.fixture
def product(svc):
    p = Product("Widget", Decimal("100"), Category.ELECTRONICS)
    svc.add_product(p, initial_stock=10)
    return p


class TestReserveStockConcurrency:
    """bugfix-04: reserve_stock must be atomic to avoid over-reservation."""

    def test_sequential_reservation_respects_stock(self, svc, product):
        assert svc.reserve_stock(product.id, 5) is True
        assert svc.reserve_stock(product.id, 5) is True
        assert svc.reserve_stock(product.id, 1) is False  # no more available

    def test_concurrent_reservation_does_not_over_reserve(self, svc, product):
        """20 threads each try to reserve 1 unit from stock=10. Only 10 should succeed."""
        results = []
        lock = threading.Lock()

        def try_reserve():
            ok = svc.reserve_stock(product.id, 1)
            with lock:
                results.append(ok)

        threads = [threading.Thread(target=try_reserve) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        successful = sum(1 for r in results if r)
        inv = svc.get_stock(product.id)
        assert successful <= 10, (
            f"Only 10 units available; {successful} reservations succeeded. "
            f"Bug: reserve_stock is not thread-safe (TOCTOU)."
        )
        assert inv.reserved <= inv.stock, (
            f"reserved ({inv.reserved}) > stock ({inv.stock}): over-reservation detected"
        )

    def test_release_restores_availability(self, svc, product):
        svc.reserve_stock(product.id, 10)
        assert svc.get_stock(product.id).available == 0
        svc.release_reservation(product.id, 5)
        assert svc.get_stock(product.id).available == 5

    def test_restock_increases_available(self, svc, product):
        svc.reserve_stock(product.id, 10)
        svc.restock(product.id, 5)
        assert svc.get_stock(product.id).available == 5

    def test_commit_sale_decrements_stock(self, svc, product):
        svc.reserve_stock(product.id, 3)
        svc.commit_sale(product.id, 3)
        inv = svc.get_stock(product.id)
        assert inv.stock == 7
        assert inv.reserved == 0
