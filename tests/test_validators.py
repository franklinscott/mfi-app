"""
Unit tests for validation functions.
"""
import pytest
from validators import (
    ValidationError, validate_not_empty, validate_positive_number,
    validate_integer, validate_date, validate_email, validate_phone
)


class TestValidators:
    """Tests for validator functions."""
    
    def test_validate_not_empty_valid(self):
        """Test validate_not_empty with valid input."""
        assert validate_not_empty('hello', 'field') == 'hello'
        assert validate_not_empty('  hello  ', 'field') == 'hello'
    
    def test_validate_not_empty_invalid(self):
        """Test validate_not_empty with invalid input."""
        with pytest.raises(ValidationError):
            validate_not_empty('', 'field')
        with pytest.raises(ValidationError):
            validate_not_empty('   ', 'field')
        with pytest.raises(ValidationError):
            validate_not_empty(None, 'field')
    
    def test_validate_positive_number_valid(self):
        """Test validate_positive_number with valid input."""
        assert validate_positive_number('100.50', 'amount') == 100.50
        assert validate_positive_number(100, 'amount') == 100.0
    
    def test_validate_positive_number_invalid(self):
        """Test validate_positive_number with invalid input."""
        with pytest.raises(ValidationError):
            validate_positive_number('-100', 'amount')
        with pytest.raises(ValidationError):
            validate_positive_number('0', 'amount')
        with pytest.raises(ValidationError):
            validate_positive_number('invalid', 'amount')
    
    def test_validate_integer_valid(self):
        """Test validate_integer with valid input."""
        assert validate_integer('100', 'count') == 100
        assert validate_integer(100, 'count') == 100
    
    def test_validate_integer_invalid(self):
        """Test validate_integer with invalid input."""
        with pytest.raises(ValidationError):
            validate_integer('100.5', 'count')
        with pytest.raises(ValidationError):
            validate_integer('invalid', 'count')
    
    def test_validate_email_valid(self):
        """Test validate_email with valid input."""
        assert validate_email('user@example.com', 'email') == 'user@example.com'
    
    def test_validate_email_invalid(self):
        """Test validate_email with invalid input."""
        with pytest.raises(ValidationError):
            validate_email('invalid.email', 'email')
        with pytest.raises(ValidationError):
            validate_email('', 'email')
    
    def test_validate_phone_valid(self):
        """Test validate_phone with valid input."""
        assert validate_phone('123-456-7890', 'phone') == '123-456-7890'
        assert validate_phone('+1 (555) 123-4567', 'phone') == '+1 (555) 123-4567'
    
    def test_validate_phone_invalid(self):
        """Test validate_phone with invalid input."""
        with pytest.raises(ValidationError):
            validate_phone('123', 'phone')  # Too short
        with pytest.raises(ValidationError):
            validate_phone('', 'phone')
