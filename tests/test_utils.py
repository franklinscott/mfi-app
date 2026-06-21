"""
Unit tests for utility functions.
"""
import pytest
from datetime import date, datetime, timedelta
from decimal import Decimal
from utils import (
    add_months, fmt_currency, fmt_date, calculate_age,
    parse_decimal, calculate_loan_metrics, safe_int, safe_float
)


class TestAddMonths:
    """Tests for add_months function."""
    
    def test_add_months_basic(self):
        """Test adding months to a date."""
        d = date(2024, 1, 15)
        result = add_months(d, 3)
        assert result == date(2024, 4, 15)
    
    def test_add_months_year_change(self):
        """Test adding months that cross year boundary."""
        d = date(2024, 11, 15)
        result = add_months(d, 3)
        assert result == date(2025, 2, 15)
    
    def test_add_months_month_end(self):
        """Test adding months handles month-end dates correctly."""
        d = date(2024, 1, 31)
        result = add_months(d, 1)
        assert result == date(2024, 2, 29)  # 2024 is leap year


class TestFormatting:
    """Tests for formatting functions."""
    
    def test_fmt_currency_decimal(self):
        """Test currency formatting with Decimal."""
        result = fmt_currency(Decimal('1000.50'))
        assert result == '1,000.50'
    
    def test_fmt_currency_float(self):
        """Test currency formatting with float."""
        result = fmt_currency(1000.5)
        assert result == '1,000.50'
    
    def test_fmt_currency_none(self):
        """Test currency formatting with None."""
        result = fmt_currency(None)
        assert result == ''
    
    def test_fmt_date_with_datetime(self):
        """Test date formatting with datetime object."""
        dt = datetime(2024, 6, 2)
        result = fmt_date(dt)
        assert result == '02 Jun 2024'
    
    def test_fmt_date_with_string(self):
        """Test date formatting with string."""
        result = fmt_date('2024-06-02')
        assert result == '02 Jun 2024'


class TestCalculations:
    """Tests for calculation functions."""
    
    def test_calculate_age(self):
        """Test age calculation."""
        birth_date = date.today() - timedelta(days=365*30)  # Approx 30 years ago
        age = calculate_age(birth_date)
        assert age == 30 or age == 29  # Allow for birthday edge case
    
    def test_parse_decimal(self):
        """Test decimal parsing."""
        assert parse_decimal('100.50') == Decimal('100.50')
        assert parse_decimal(100) == Decimal('100')
        assert parse_decimal(None) == Decimal('0')
        assert parse_decimal('invalid') == Decimal('0')
    
    def test_calculate_loan_metrics(self):
        """Test loan metrics calculation."""
        result = calculate_loan_metrics(1000, 20, 50)
        assert result['total_due'] == Decimal('1200')
        assert result['total_interest'] == Decimal('200')
        assert result['installment_amount'] == Decimal('24')
    
    def test_safe_int(self):
        """Test safe integer conversion."""
        assert safe_int('100') == 100
        assert safe_int('invalid') == 0
        assert safe_int(100.5) == 100
        assert safe_int(None, 5) == 5
    
    def test_safe_float(self):
        """Test safe float conversion."""
        assert safe_float('100.5') == 100.5
        assert safe_float('invalid') == 0.0
        assert safe_float('100') == 100.0
        assert safe_float(None, 5.0) == 5.0
