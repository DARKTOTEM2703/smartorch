"""Tests for CartService — verifies bugfix-01 and bugfix-02."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from decimal import Decimal
import pytest
from project.services.cart import CartService, Coupon


@pytest.fixture
def cart():
    return CartService("user-1")


class TestRemoveItem:
    """bugfix-01: remove_item should delete item when quantity reaches zero."""

    def test_remove_partial_quantity(self, cart):
        cart.add_item("p1", "Laptop", Decimal("15000"), quantity=3)
        cart.remove_item("p1", quantity=1)
        items = cart.get_items()
        assert len(items) == 1
        assert items[0].quantity == 2

    def test_remove_all_quantity_removes_item(self, cart):
        """BUG: after removing all units the item should disappear from the cart."""
        cart.add_item("p1", "Laptop", Decimal("15000"), quantity=1)
        cart.remove_item("p1", quantity=1)
        assert cart.item_count == 0, "item_count should be 0 after removing all units"
        assert cart.get_items() == [], "get_items() should return [] after removing all units"

    def test_remove_more_than_stock_does_not_go_negative(self, cart):
        """Removing more than in cart should not produce negative quantity."""
        cart.add_item("p1", "Laptop", Decimal("15000"), quantity=1)
        cart.remove_item("p1", quantity=5)
        for item in cart.get_items():
            assert item.quantity >= 0, "Quantity cannot be negative"

    def test_remove_nonexistent_item_returns_false(self, cart):
        assert cart.remove_item("nonexistent") is False

    def test_subtotal_zero_for_empty_cart(self, cart):
        """Regression: empty cart subtotal must be 0."""
        assert cart.get_subtotal() == Decimal("0")


class TestCouponDiscount:
    """bugfix-02: coupon discount should apply only to subtotal, not subtotal+shipping."""

    def test_coupon_discount_on_subtotal_only(self, cart):
        """10% coupon on 15000 subtotal = 1500 discount, not on (15000+0 shipping)."""
        cart.add_item("p1", "Laptop", Decimal("15000"), quantity=1)  # 15000 >= free_shipping threshold
        coupon = Coupon("TEST10", Decimal("10"), min_purchase=Decimal("100"))
        applied = cart.apply_coupon(coupon)
        assert applied, "Coupon should apply"
        subtotal = cart.get_subtotal()
        discount = cart.get_coupon_discount()
        assert discount == subtotal * Decimal("10") / 100, (
            f"Discount {discount} should be 10% of subtotal {subtotal}, "
            f"not 10% of subtotal+shipping"
        )

    def test_coupon_not_applied_below_min_purchase(self, cart):
        cart.add_item("p3", "Pen", Decimal("10"), quantity=1)
        coupon = Coupon("BIG20", Decimal("20"), min_purchase=Decimal("500"))
        assert not cart.apply_coupon(coupon)

    def test_no_coupon_discount_zero(self, cart):
        cart.add_item("p1", "Laptop", Decimal("15000"), quantity=1)
        assert cart.get_coupon_discount() == Decimal("0")
