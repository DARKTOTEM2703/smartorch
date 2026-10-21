"""Tests for PricingService — verifies bugfix-03 (apply_percentage_discount)."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from decimal import Decimal
import pytest
from project.services.pricing import PricingService
from project.models.product import Product, Category


class TestApplyPercentageDiscount:
    """bugfix-03: apply_percentage_discount must return discounted price, not discount amount."""

    def test_10_percent_off_1000(self):
        result = PricingService.apply_percentage_discount(Decimal("1000"), Decimal("10"))
        assert result == Decimal("900.00"), (
            f"10% off 1000 should be 900, got {result}. "
            f"Bug: function returns discount amount (100) instead of discounted price."
        )

    def test_25_percent_off_200(self):
        result = PricingService.apply_percentage_discount(Decimal("200"), Decimal("25"))
        assert result == Decimal("150.00")

    def test_0_percent_returns_original(self):
        result = PricingService.apply_percentage_discount(Decimal("500"), Decimal("0"))
        assert result == Decimal("500.00")

    def test_100_percent_returns_zero(self):
        result = PricingService.apply_percentage_discount(Decimal("500"), Decimal("100"))
        assert result == Decimal("0.00")

    def test_result_less_than_original(self):
        price = Decimal("999.99")
        result = PricingService.apply_percentage_discount(price, Decimal("15"))
        assert result < price, "Discounted price must be less than original"


class TestBulkDiscount:
    def test_no_discount_below_10(self):
        assert PricingService.calculate_bulk_discount(9) == Decimal("0")

    def test_5_percent_at_10(self):
        assert PricingService.calculate_bulk_discount(10) == Decimal("5")

    def test_10_percent_at_20(self):
        assert PricingService.calculate_bulk_discount(20) == Decimal("10")

    def test_15_percent_at_50(self):
        assert PricingService.calculate_bulk_discount(50) == Decimal("15")

    def test_15_percent_above_50(self):
        assert PricingService.calculate_bulk_discount(100) == Decimal("15")


class TestFinalPrice:
    """calculate_final_price uses apply_percentage_discount — also broken until bug is fixed."""

    def test_final_price_with_bulk_discount(self):
        product = Product("Widget", Decimal("100"), Category.ELECTRONICS)
        # 10 units → 5% bulk discount → 95.00
        result = PricingService.calculate_final_price(product, quantity=10)
        assert result == Decimal("95.00"), f"Expected 95.00, got {result}"

    def test_final_price_no_discount(self):
        product = Product("Widget", Decimal("100"), Category.ELECTRONICS)
        result = PricingService.calculate_final_price(product, quantity=1)
        assert result == Decimal("100"), f"No discount: expected 100, got {result}"
