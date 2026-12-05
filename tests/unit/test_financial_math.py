"""Unit tests for financial mathematics functions."""

from datetime import date
from decimal import Decimal, getcontext

import pytest

from bond_intelligence.domain.cashflows import CashFlow
from bond_intelligence.domain.financial_math import (
    discount_factor,
    future_value,
    npv,
    present_value,
    xirr,
    xnpv,
)


class TestDiscountFactor:
    """Tests for discount_factor."""

    def test_positive_rate_periods(self):
        result = discount_factor(Decimal("0.10"), 2)
        expected = Decimal("1") / (Decimal("1") + Decimal("0.10")) ** 2
        assert result == expected

    def test_zero_periods(self):
        result = discount_factor(Decimal("0.10"), 0)
        assert result == Decimal("1")

    def test_zero_rate(self):
        result = discount_factor(Decimal("0"), 5)
        assert result == Decimal("1")

    def test_rate_type_error_float(self):
        with pytest.raises(TypeError):
            discount_factor(0.10, 2)  # type: ignore[arg-type]

    def test_periods_type_error_float(self):
        with pytest.raises(TypeError):
            discount_factor(Decimal("0.10"), 2.0)  # type: ignore[arg-type]

    def test_periods_negative(self):
        with pytest.raises(ValueError):
            discount_factor(Decimal("0.10"), -1)

    def test_rate_minus_one_rejected(self):
        with pytest.raises(ValueError):
            discount_factor(Decimal("-1"), 2)

    def test_rate_below_minus_one_rejected(self):
        with pytest.raises(ValueError):
            discount_factor(Decimal("-1.5"), 2)


class TestPresentValue:
    """Tests for present_value."""

    def test_mandatory_example(self):
        """PV: 1210 через два периода под 10% = 1000."""
        result = present_value(Decimal("1210"), Decimal("0.10"), 2)
        expected = Decimal("1000")
        assert abs(result - expected) < Decimal("1e-20")

    def test_zero_periods(self):
        result = present_value(Decimal("1000"), Decimal("0.10"), 0)
        assert result == Decimal("1000")

    def test_rate_type_error_float(self):
        with pytest.raises(TypeError):
            present_value(Decimal("1000"), 0.10, 2)  # type: ignore[arg-type]

    def test_amount_type_error_float(self):
        with pytest.raises(TypeError):
            present_value(1000.0, Decimal("0.10"), 2)  # type: ignore[arg-type]


class TestFutureValue:
    """Tests for future_value."""

    def test_mandatory_example(self):
        """FV: 1000 через два периода под 10% = 1210."""
        result = future_value(Decimal("1000"), Decimal("0.10"), 2)
        expected = Decimal("1210")
        assert abs(result - expected) < Decimal("1e-20")

    def test_zero_periods(self):
        result = future_value(Decimal("1000"), Decimal("0.10"), 0)
        assert result == Decimal("1000")

    def test_rate_type_error_float(self):
        with pytest.raises(TypeError):
            future_value(Decimal("1000"), 0.10, 2)  # type: ignore[arg-type]


class TestNpv:
    """Tests for npv."""

    def test_mandatory_example(self):
        """NPV: платежи 110 и 121 под 10% = 200."""
        result = npv(Decimal("0.10"), [Decimal("110"), Decimal("121")])
        expected = Decimal("200")
        assert abs(result - expected) < Decimal("1e-20")

    def test_empty_amounts_rejected(self):
        with pytest.raises(ValueError):
            npv(Decimal("0.10"), [])

    def test_amount_type_error_float(self):
        with pytest.raises(TypeError):
            npv(Decimal("0.10"), [100.0])  # type: ignore[list-item]

    def test_rate_type_error_float(self):
        with pytest.raises(TypeError):
            npv(0.10, [Decimal("100")])  # type: ignore[arg-type]

    def test_rate_minus_one_rejected(self):
        with pytest.raises(ValueError):
            npv(Decimal("-1"), [Decimal("100")])


class TestXnpv:
    """Tests for xnpv."""

    def test_single_flow_at_base_date(self):
        cf = CashFlow(date(2024, 1, 1), Decimal("1000"))
        result = xnpv(Decimal("0.10"), [cf])
        assert result == Decimal("1000")

    def test_unsorted_flows(self):
        cfs = [
            CashFlow(date(2024, 3, 1), Decimal("100")),
            CashFlow(date(2024, 1, 1), Decimal("1000")),
        ]
        result = xnpv(Decimal("0.10"), cfs)
        # Base date is 2024-01-01 (leap year: Jan=31, Feb=29 -> 60 days to Mar 1)
        # Flow at 2024-01-01: 1000 / (1.1)^0 = 1000
        # Flow at 2024-03-01: 100 / (1.1)^(60/365)
        expected = Decimal("1000") + Decimal("100") / (
            Decimal("1") + Decimal("0.10")
        ) ** (Decimal(60) / Decimal("365"))
        assert abs(result - expected) < Decimal("1e-20")

    def test_multiple_flows_same_date(self):
        cfs = [
            CashFlow(date(2024, 1, 1), Decimal("500")),
            CashFlow(date(2024, 1, 1), Decimal("300")),
            CashFlow(date(2024, 1, 1), Decimal("200")),
        ]
        result = xnpv(Decimal("0.10"), cfs)
        assert result == Decimal("1000")

    def test_empty_cashflows_rejected(self):
        with pytest.raises(ValueError):
            xnpv(Decimal("0.10"), [])

    def test_non_cashflow_element_rejected(self):
        with pytest.raises(TypeError):
            xnpv(Decimal("0.10"), [("not", "a cashflow")])  # type: ignore[list-item]

    def test_rate_type_error_float(self):
        cf = CashFlow(date(2024, 1, 1), Decimal("1000"))
        with pytest.raises(TypeError):
            xnpv(0.10, [cf])  # type: ignore[arg-type]


class TestXirr:
    """Tests for xirr."""

    def test_mandatory_15_percent(self):
        """XIRR: -1000 и +1150 через 365 дней = 15%."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2024, 1, 1), Decimal("1150")),
        ]
        result = xirr(cfs)
        expected = Decimal("0.15")
        assert abs(result - expected) < Decimal("1e-10")

    def test_mandatory_negative_10_percent(self):
        """XIRR: -1000 и +900 через 365 дней = -10%."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2024, 1, 1), Decimal("900")),
        ]
        result = xirr(cfs)
        expected = Decimal("-0.10")
        assert abs(result - expected) < Decimal("1e-10")

    def test_mandatory_zero_percent(self):
        """XIRR: -1000 и +1000 через 365 дней = 0%."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2024, 1, 1), Decimal("1000")),
        ]
        result = xirr(cfs)
        expected = Decimal("0")
        assert abs(result - expected) < Decimal("1e-10")

    def test_mandatory_150_percent(self):
        """XIRR: -1000 и +2500 через 365 дней = 150%."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2024, 1, 1), Decimal("2500")),
        ]
        result = xirr(cfs)
        expected = Decimal("1.50")
        assert abs(result - expected) < Decimal("1e-10")

    def test_xnpv_at_xirr_is_zero(self):
        """XNPV при найденном XIRR близок к нулю."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2023, 6, 30), Decimal("300")),
            CashFlow(date(2023, 12, 31), Decimal("800")),
        ]
        rate = xirr(cfs)
        result = xnpv(rate, cfs)
        assert abs(result) < Decimal("1e-8")

    def test_unsorted_flows(self):
        cfs = [
            CashFlow(date(2024, 1, 1), Decimal("1150")),
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
        ]
        result = xirr(cfs)
        expected = Decimal("0.15")
        assert abs(result - expected) < Decimal("1e-10")

    def test_multiple_flows_same_date(self):
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-600")),
            CashFlow(date(2023, 1, 1), Decimal("-400")),
            CashFlow(date(2024, 1, 1), Decimal("1150")),
        ]
        result = xirr(cfs)
        expected = Decimal("0.15")
        assert abs(result - expected) < Decimal("1e-10")

    def test_leap_year(self):
        """XIRR с учетом високосного года (29.02.2024–28.02.2025)."""
        # 2024 — високосный год, 29 Feb существует
        # С 2024-02-29 по 2025-02-28 — 365 дней (Actual/365 Fixed)
        cfs = [
            CashFlow(date(2024, 2, 29), Decimal("-1000")),
            CashFlow(date(2025, 2, 28), Decimal("1150")),
        ]
        result = xirr(cfs)
        # Actual/365 Fixed: t = 365/365 = 1.0
        # Ирир при t=1: r = 1150/1000 - 1 = 0.15
        expected = Decimal("0.15")
        assert abs(result - expected) < Decimal("1e-10")

    def test_360_days(self):
        """XIRR for 360-day period (no leap year, 2023-01-01 to 2023-12-27)."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2023, 12, 27), Decimal("1150")),
        ]
        result = xirr(cfs)
        # Actual/365 Fixed: 360 дней от 2023-01-01 до 2023-12-27
        expected = (Decimal("1150") / Decimal("1000")) ** (
            Decimal("365") / Decimal("360")
        ) - Decimal("1")
        assert abs(result - expected) < Decimal("1e-10")

    def test_364_days(self):
        """XIRR for 364-day period (2023-01-01 to 2023-12-31)."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2023, 12, 31), Decimal("1150")),
        ]
        result = xirr(cfs)
        # Actual/365 Fixed: 364 дня от 2023-01-01 до 2023-12-31
        expected = (Decimal("1150") / Decimal("1000")) ** (
            Decimal("365") / Decimal("364")
        ) - Decimal("1")
        assert abs(result - expected) < Decimal("1e-10")

    def test_366_days(self):
        """XIRR за 366 дней (високосный период)."""
        cfs = [
            CashFlow(date(2024, 2, 29), Decimal("-1000")),
            CashFlow(date(2025, 3, 1), Decimal("1150")),
        ]
        result = xirr(cfs)
        expected = (Decimal("1150") / Decimal("1000")) ** (
            Decimal("365") / Decimal("366")
        ) - Decimal("1")
        assert abs(result - expected) < Decimal("1e-10")

    def test_empty_cashflows_rejected(self):
        with pytest.raises(ValueError):
            xirr([])

    def test_single_flow_rejected(self):
        with pytest.raises(ValueError):
            xirr([CashFlow(date(2024, 1, 1), Decimal("1000"))])

    def test_first_flow_positive_rejected(self):
        with pytest.raises(ValueError):
            xirr(
                [
                    CashFlow(date(2024, 1, 1), Decimal("1000")),
                    CashFlow(date(2025, 1, 1), Decimal("-1150")),
                ]
            )

    def test_negative_subsequent_flow_rejected(self):
        with pytest.raises(ValueError):
            xirr(
                [
                    CashFlow(date(2024, 1, 1), Decimal("-1000")),
                    CashFlow(date(2025, 1, 1), Decimal("500")),
                    CashFlow(date(2026, 1, 1), Decimal("-200")),
                ]
            )

    def test_no_positive_later_flow_rejected(self):
        with pytest.raises(ValueError):
            xirr(
                [
                    CashFlow(date(2024, 1, 1), Decimal("-1000")),
                    CashFlow(date(2025, 1, 1), Decimal("0")),
                ]
            )

    def test_all_flows_same_date_rejected(self):
        with pytest.raises(ValueError):
            xirr(
                [
                    CashFlow(date(2024, 1, 1), Decimal("-1000")),
                    CashFlow(date(2024, 1, 1), Decimal("500")),
                ]
            )

    def test_ambiguous_sequence_rejected(self):
        """-100, +230, -132 с интервалами 365 дней — неоднозначно."""
        with pytest.raises(ValueError):
            xirr(
                [
                    CashFlow(date(2024, 1, 1), Decimal("-100")),
                    CashFlow(date(2025, 1, 1), Decimal("230")),
                    CashFlow(date(2026, 1, 1), Decimal("-132")),
                ]
            )

    def test_scale_invariance(self):
        """Устойчивость при изменении масштаба денежных потоков."""
        cfs_small = [
            CashFlow(date(2023, 1, 1), Decimal("-1")),
            CashFlow(date(2024, 1, 1), Decimal("1.15")),
        ]
        cfs_large = [
            CashFlow(date(2023, 1, 1), Decimal("-1000000")),
            CashFlow(date(2024, 1, 1), Decimal("1150000")),
        ]
        result_small = xirr(cfs_small)
        result_large = xirr(cfs_large)
        assert abs(result_small - result_large) < Decimal("1e-10")

    def test_global_context_independence(self):
        """Независимость от глобального Decimal-контекста."""
        original_prec = getcontext().prec
        try:
            getcontext().prec = 6
            cfs = [
                CashFlow(date(2023, 1, 1), Decimal("-1000")),
                CashFlow(date(2024, 1, 1), Decimal("1150")),
            ]
            result = xirr(cfs)
            expected = Decimal("0.15")
            assert abs(result - expected) < Decimal("1e-6")
        finally:
            getcontext().prec = original_prec

    def test_non_cashflow_element_rejected(self):
        with pytest.raises(TypeError):
            xirr([("not", "a cashflow")])  # type: ignore[list-item]

    def test_tolerance_negative_rejected(self):
        cfs = [
            CashFlow(date(2024, 1, 1), Decimal("-1000")),
            CashFlow(date(2025, 1, 1), Decimal("1150")),
        ]
        with pytest.raises(ValueError):
            xirr(cfs, tolerance=Decimal("-1"))

    def test_max_iterations_zero_rejected(self):
        cfs = [
            CashFlow(date(2024, 1, 1), Decimal("-1000")),
            CashFlow(date(2025, 1, 1), Decimal("1150")),
        ]
        with pytest.raises(ValueError):
            xirr(cfs, max_iterations=0)

    def test_xirr_negative_two_thousand_p2000(self):
        """XIRR: -1000 и +2000 через 365 дней = 100%."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2024, 1, 1), Decimal("2000")),
        ]
        result = xirr(cfs)
        expected = Decimal("1")
        assert abs(result - expected) < Decimal("1e-10")

    def test_xirr_negative_eleven_thousand_p11000(self):
        """XIRR: -1000 и +11000 через 365 дней = 1000%."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2024, 1, 1), Decimal("11000")),
        ]
        result = xirr(cfs)
        expected = Decimal("10")
        assert abs(result - expected) < Decimal("1e-10")

    def test_xirr_negative_zero_point_zero_zero01(self):
        """XIRR: -1000 и +0.0001 через 365 дней ≈ -1."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2024, 1, 1), Decimal("0.0001")),
        ]
        result = xirr(cfs)
        expected = Decimal("-0.9999999")
        assert abs(result - expected) < Decimal("1e-6")

    def test_xirr_scale_invariance_mandatory(self):
        """XIRR scale invariance: -1000 и +1150 через 365 дней = 15%."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1000")),
            CashFlow(date(2024, 1, 1), Decimal("1150")),
        ]
        result = xirr(cfs)
        expected = Decimal("0.15")
        assert abs(result - expected) < Decimal("1e-10")

    def test_xirr_scale_invariance_negative(self):
        """XIRR scale invariance: -1 и +1.15 через 365 дней = 15%."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1")),
            CashFlow(date(2024, 1, 1), Decimal("1.15")),
        ]
        result = xirr(cfs)
        expected = Decimal("0.15")
        assert abs(result - expected) < Decimal("1e-10")

    def test_xirr_scale_invariance_tiny(self):
        """XIRR scale invariance: -1e-20 и +1.15e-20 через 365 дней = 15%."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1e-20")),
            CashFlow(date(2024, 1, 1), Decimal("1.15e-20")),
        ]
        result = xirr(cfs)
        expected = Decimal("0.15")
        assert abs(result - expected) < Decimal("1e-10")

    def test_xirr_scale_invariance_huge(self):
        """XIRR scale invariance: -1e20 и +1.15e20 через 365 дней = 15%."""
        cfs = [
            CashFlow(date(2023, 1, 1), Decimal("-1e20")),
            CashFlow(date(2024, 1, 1), Decimal("1.15e20")),
        ]
        result = xirr(cfs)
        expected = Decimal("0.15")
        assert abs(result - expected) < Decimal("1e-10")
