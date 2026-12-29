import sys
import os
import pytest
from decimal import Decimal, InvalidOperation

# Insert parent directory (app dir) into sys.path
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)

import importlib
app = importlib.import_module("app")


class TestValidateAssetCode:
    def test_valid_simple(self):
        app.validate_asset_code("ORBIT")

    def test_valid_lowercase(self):
        app.validate_asset_code("orbit")

    def test_valid_with_digits(self):
        app.validate_asset_code("COIN1")

    def test_valid_12_chars(self):
        app.validate_asset_code("ABCDEF123456")

    def test_empty_raises(self):
        with pytest.raises(app.OrbitJarError):
            app.validate_asset_code("")

    def test_too_long_13_chars_raises(self):
        with pytest.raises(app.OrbitJarError):
            app.validate_asset_code("ABCDEFGHIJKLM")

    def test_invalid_symbol_raises(self):
        with pytest.raises(app.OrbitJarError):
            app.validate_asset_code("ORBIT$")


class TestValidateAmount:
    def test_valid_simple(self):
        app.validate_amount("100")

    def test_zero_raises(self):
        with pytest.raises(app.OrbitJarError):
            app.validate_amount("0")

    def test_negative_raises(self):
        with pytest.raises(app.OrbitJarError):
            app.validate_amount("-5")

    def test_seven_decimal_places_ok(self):
        app.validate_amount("0.0000001")

    def test_eight_decimal_places_raises(self):
        with pytest.raises(app.OrbitJarError):
            app.validate_amount("0.00000001")

    def test_non_numeric_raises(self):
        with pytest.raises(app.OrbitJarError):
            app.validate_amount("abc")

    def test_huge_over_max_raises(self):
        with pytest.raises(app.OrbitJarError):
            app.validate_amount("99999999999999")

    def test_trailing_zeros_normalized(self):
        result = app.validate_amount("25.5000000")
        assert result == "25.5"


class TestValidateMembers:
    def test_zero_members_raises(self):
        with pytest.raises(app.OrbitJarError):
            app.validate_members(0)

    def test_one_member_ok(self):
        app.validate_members(1)

    def test_five_members_ok(self):
        app.validate_members(5)

    def test_six_members_raises(self):
        with pytest.raises(app.OrbitJarError):
            app.validate_members(6)


class TestExpectedBalances:
    def test_basic_integers(self):
        result = app.expected_balances("100", "25", 3)
        assert result["member_each"] == Decimal("75")
        assert result["jar_total"] == Decimal("75")

    def test_decimals(self):
        result = app.expected_balances("10.5", "0.25", 2)
        assert result["member_each"] == Decimal("10.25")
        assert result["jar_total"] == Decimal("0.5")


class TestAppSourceConstants:
    def test_contains_testnet_passphrase(self):
        app_path = os.path.join(APP_DIR, "app.py")
        with open(app_path, "r", encoding="utf-8") as f:
            source = f.read()
        assert "TESTNET_NETWORK_PASSPHRASE" in source

    def test_does_not_contain_public_passphrase(self):
        app_path = os.path.join(APP_DIR, "app.py")
        with open(app_path, "r", encoding="utf-8") as f:
            source = f.read()
        assert "PUBLIC_NETWORK_PASSPHRASE" not in source

