"""Tests for OrderService — verifies feature-01 (process_refund) and feature-02 (get_orders_by_status with user_id)."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from decimal import Decimal
import pytest
from project.services.inventory import InventoryService
from project.services.order_service import OrderService
from project.models.product import Product, Category
from project.models.user import User
from project.models.order import OrderStatus


@pytest.fixture
def inv():
    svc = InventoryService()
    p1 = Product("Laptop", Decimal("15000"), Category.ELECTRONICS)
    p2 = Product("Mouse", Decimal("300"), Category.ELECTRONICS)
    svc.add_product(p1, initial_stock=20)
    svc.add_product(p2, initial_stock=50)
    return svc, p1, p2


@pytest.fixture
def order_svc(inv):
    inventory, _, _ = inv
    return OrderService(inventory), inv


@pytest.fixture
def user_a():
    return User(email="alice@example.com", name="Alice", id="user-alice")


@pytest.fixture
def user_b():
    return User(email="bob@example.com", name="Bob", id="user-bob")


def _make_order(svc, inventory, products, user, quantity=1):
    inv_svc, p1, p2 = inventory
    items = [{"product_id": p1.id, "quantity": quantity,
              "unit_price": p1.price, "discount_pct": Decimal("0")}]
    return svc.create_order(user, items)


class TestGetOrdersByStatus:
    """feature-02: get_orders_by_status must filter by user_id when provided."""

    def test_filter_by_status_only(self, order_svc, inv, user_a, user_b):
        svc, inventory = order_svc
        o1 = _make_order(svc, inventory, None, user_a)
        o2 = _make_order(svc, inventory, None, user_b)
        pending = svc.get_orders_by_status(OrderStatus.PENDING)
        assert len(pending) == 2

    def test_filter_by_status_and_user(self, order_svc, inv, user_a, user_b):
        """BUG: user_id filter is ignored — both users' orders are returned."""
        svc, inventory = order_svc
        o_alice = _make_order(svc, inventory, None, user_a)
        o_bob = _make_order(svc, inventory, None, user_b)
        alice_orders = svc.get_orders_by_status(OrderStatus.PENDING, user_id=user_a.id)
        assert len(alice_orders) == 1, (
            f"Expected 1 order for Alice, got {len(alice_orders)}. "
            f"Bug: user_id parameter is not used in the filter."
        )
        assert alice_orders[0].user_id == user_a.id

    def test_filter_returns_empty_for_unknown_user(self, order_svc, inv, user_a):
        svc, inventory = order_svc
        _make_order(svc, inventory, None, user_a)
        result = svc.get_orders_by_status(OrderStatus.PENDING, user_id="nobody")
        assert result == []


class TestProcessRefund:
    """feature-01: process_refund must be implemented."""

    def _make_delivered_order(self, svc, inv, user):
        inv_svc, p1, p2 = inv
        items = [{"product_id": p1.id, "quantity": 2,
                  "unit_price": p1.price, "discount_pct": Decimal("0")}]
        order = svc.create_order(user, items)
        svc.confirm_order(order.id)
        svc.ship_order(order.id)
        svc.deliver_order(order.id)
        return order

    def test_full_refund_changes_status(self, order_svc, inv, user_a):
        svc, inventory = order_svc
        inv_svc = inventory[0]
        order = self._make_delivered_order(svc, inventory, user_a)
        result = svc.process_refund(order.id)
        assert result is True
        assert order.status == OrderStatus.REFUNDED

    def test_full_refund_restocks_inventory(self, order_svc, inv, user_a):
        svc, inventory = order_svc
        inv_svc, p1, _ = inventory
        stock_before = inv_svc.get_stock(p1.id).stock
        order = self._make_delivered_order(svc, inventory, user_a)
        svc.process_refund(order.id)
        stock_after = inv_svc.get_stock(p1.id).stock
        assert stock_after == stock_before, (
            f"Stock should be restored after refund. "
            f"Before: {stock_before}, after: {stock_after}"
        )

    def test_partial_refund_keeps_status_delivered(self, order_svc, inv, user_a):
        """Partial refund: order stays DELIVERED, only returned items are restocked."""
        svc, inventory = order_svc
        inv_svc, p1, _ = inventory
        order = self._make_delivered_order(svc, inventory, user_a)
        # Return 1 of the 2 units
        result = svc.process_refund(order.id, items_to_refund=[
            {"product_id": p1.id, "quantity": 1}
        ])
        assert result is True
        assert order.status == OrderStatus.DELIVERED  # still delivered (partial)

    def test_cannot_refund_pending_order(self, order_svc, inv, user_a):
        svc, inventory = order_svc
        order = _make_order(svc, inventory, None, user_a)
        with pytest.raises((ValueError, Exception)):
            svc.process_refund(order.id)
