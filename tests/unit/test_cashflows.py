"""Unit tests for CashFlow model."""

from datetime import date
from decimal import Decimal

import pytest

from bond_intelligence.domain.cashflows import CashFlow


class TestCashFlowCreation:
    """Tests for CashFlow instantiation and validation."""

    def test_valid_positive_flow(self):
        cf = CashFlow(date(2024, 1, 15), Decimal("1000.00"))
        assert cf.date == date(2024, 1, 15)
        assert cf.amount == Decimal("1000.00")

    def test_valid_negative_flow(self):
        cf = CashFlow(date(2024, 1, 15), Decimal("-500.00"))
        assert cf.amount == Decimal("-500.00")

    def test_valid_zero_flow(self):
        cf = CashFlow(date(2024, 1, 15), Decimal("0"))
        assert cf.amount == Decimal("0")

    def test_immutable_date(self):
        cf = CashFlow(date(2024, 1, 15), Decimal("1000"))
        with pytest.raises(AttributeError):
            cf.date = date(2025, 1, 1)

    def test_immutable_amount(self):
        cf = CashFlow(date(2024, 1, 15), Decimal("1000"))
        with pytest.raises(AttributeError):
            cf.amount = Decimal("2000")

    def test_date_type_error(self):
        with pytest.raises(TypeError):
            CashFlow("2024-01-15", Decimal("1000"))  # type: ignore[arg-type]

    def test_amount_type_error_float(self):
        with pytest.raises(TypeError):
            CashFlow(date(2024, 1, 15), 1000.0)  # type: ignore[arg-type]

    def test_amount_type_error_int(self):
        with pytest.raises(TypeError):
            CashFlow(date(2024, 1, 15), 1000)  # type: ignore[arg-type]

    def test_amount_nan_rejected(self):
        with pytest.raises(ValueError):
            CashFlow(date(2024, 1, 15), Decimal("NaN"))

    def test_amount_infinity_rejected(self):
        with pytest.raises(ValueError):
            CashFlow(date(2024, 1, 15), Decimal("Infinity"))

    def test_amount_negative_infinity_rejected(self):
        with pytest.raises(ValueError):
            CashFlow(date(2024, 1, 15), Decimal("-Infinity"))

    def test_repr(self):
        cf = CashFlow(date(2024, 3, 15), Decimal("1250.50"))
        r = repr(cf)
        assert "2024-03-15" in r
        assert "1250.50" in r
