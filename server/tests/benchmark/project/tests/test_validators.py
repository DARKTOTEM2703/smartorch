"""Tests for validators — verifies bugfix-05 (validate_phone country code)."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

import pytest
from project.utils.validators import validate_email, validate_phone, validate_zip_code, validate_sku


class TestValidatePhone:
    """bugfix-05: validate_phone must accept 12-digit numbers (country code +52)."""

    # Should pass (currently pass)
    def test_valid_10_digit(self):
        assert validate_phone("5512345678") is True

    def test_valid_10_digit_with_spaces(self):
        assert validate_phone("55 1234 5678") is True

    def test_valid_10_digit_with_dashes(self):
        assert validate_phone("55-1234-5678") is True

    # Should pass (currently fail due to bug)
    def test_valid_with_country_code_no_plus(self):
        """52 + 10 digits = 12 digits — valid Mexican number with country code."""
        assert validate_phone("525512345678") is True, (
            "12-digit number (52 + 10) should be valid. "
            "Bug: only accepts exactly 10 digits."
        )

    def test_valid_with_plus_country_code(self):
        """'+52' prefix followed by 10 digits."""
        assert validate_phone("+52 55 1234 5678") is True, (
            "+52 format should be valid. Bug: only accepts exactly 10 digits."
        )

    def test_valid_with_plus_country_code_compact(self):
        assert validate_phone("+525512345678") is True

    # Should fail
    def test_invalid_too_short(self):
        assert validate_phone("12345") is False

    def test_invalid_letters(self):
        assert validate_phone("55ABC45678") is False

    def test_invalid_11_digits(self):
        assert validate_phone("55123456789") is False  # 11 digits — not valid


class TestValidateEmail:
    def test_valid_simple(self):
        assert validate_email("user@example.com") is True

    def test_valid_with_plus(self):
        assert validate_email("user+tag@example.com") is True

    def test_valid_subdomain(self):
        assert validate_email("user@mail.example.com") is True

    def test_invalid_no_at(self):
        assert validate_email("userexample.com") is False

    def test_invalid_no_domain(self):
        assert validate_email("user@") is False


class TestValidateZipCode:
    def test_valid_mx(self):
        assert validate_zip_code("06600", "MX") is True

    def test_invalid_mx_letters(self):
        assert validate_zip_code("0660A", "MX") is False

    def test_invalid_mx_4_digits(self):
        assert validate_zip_code("0660", "MX") is False

    def test_valid_us(self):
        assert validate_zip_code("90210", "US") is True

    def test_valid_us_extended(self):
        assert validate_zip_code("90210-1234", "US") is True
