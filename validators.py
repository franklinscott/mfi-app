"""
Input validation and error handling utilities.
"""
import logging
from functools import wraps
from flask import jsonify, redirect, url_for, session, flash, request, render_template
from flask_wtf.csrf import generate_csrf

logger = logging.getLogger(__name__)


class ValidationError(Exception):
    """Custom exception for validation errors."""
    def __init__(self, message, field=None):
        self.message = message
        self.field = field
        super().__init__(message)


def validate_not_empty(value, field_name):
    """Validate that a value is not empty."""
    if not value or (isinstance(value, str) and not value.strip()):
        raise ValidationError(f"{field_name} is required", field_name)
    return value.strip() if isinstance(value, str) else value


def validate_positive_number(value, field_name):
    """Validate that a value is a positive number."""
    try:
        num = float(value)
        if num <= 0:
            raise ValidationError(f"{field_name} must be positive", field_name)
        return num
    except (ValueError, TypeError):
        raise ValidationError(f"{field_name} must be a valid number", field_name)


def validate_integer(value, field_name):
    """Validate that a value is an integer."""
    try:
        return int(value)
    except (ValueError, TypeError):
        raise ValidationError(f"{field_name} must be a valid integer", field_name)


def validate_date(value, field_name, format='%Y-%m-%d'):
    """Validate that a value is a valid date."""
    from datetime import datetime
    try:
        return datetime.strptime(str(value), format)
    except ValueError:
        raise ValidationError(f"{field_name} must be a valid date ({format})", field_name)


def validate_phone(value, field_name):
    """Validate phone number format (basic)."""
    import re
    value = validate_not_empty(value, field_name)
    if not re.match(r'^[\d\s\-\+\(\)]{7,20}$', value):
        raise ValidationError(f"{field_name} format is invalid", field_name)
    return value


def validate_email(value, field_name):
    """Validate email format."""
    import re
    value = validate_not_empty(value, field_name)
    if not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', value):
        raise ValidationError(f"{field_name} format is invalid", field_name)
    return value


def error_response(message, status_code=400, data=None):
    """Return a standardized error JSON response."""
    response = {
        'success': False,
        'error': message,
        'status': status_code
    }
    if data:
        response['data'] = data
    return jsonify(response), status_code


def success_response(message='Success', data=None, status_code=200):
    """Return a standardized success JSON response."""
    response = {
        'success': True,
        'message': message,
        'status': status_code
    }
    if data:
        response['data'] = data
    return jsonify(response), status_code


def login_required(f):
    """Decorator to require login."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login', next=request.path))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    """Decorator to require admin role."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login', next=request.path))
        if session.get('role') != 'admin':
            return render_template('403.html'), 403
        return f(*args, **kwargs)
    return decorated


def manager_required(f):
    """Decorator to require manager or admin role."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login', next=request.path))
        if session.get('role') not in ('admin', 'manager'):
            return render_template('403.html'), 403
        return f(*args, **kwargs)
    return decorated


def role_required(*roles):
    """Decorator factory for explicit role-based access control."""
    allowed = set(roles) | {'admin'}

    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if 'user_id' not in session:
                return redirect(url_for('login', next=request.path))
            if session.get('role') not in allowed:
                return render_template('403.html'), 403
            return f(*args, **kwargs)
        return decorated
    return decorator


def accountant_required(f):
    """Require accountant, manager, or admin role."""
    return role_required('accountant', 'manager')(f)


def cash_ops_required(f):
    """Require cashier, officer, manager, or admin role for cash collection workflows."""
    return role_required('cashier', 'officer', 'manager')(f)


def validate_password_strength(password, field_name='Password'):
    """Validate password meets minimum security requirements (8+ chars, 1 uppercase, 1 digit)."""
    if not password or len(password) < 8:
        raise ValidationError(f"{field_name} must be at least 8 characters", field_name)
    if not any(c.isupper() for c in password):
        raise ValidationError(f"{field_name} must contain at least one uppercase letter", field_name)
    if not any(c.isdigit() for c in password):
        raise ValidationError(f"{field_name} must contain at least one digit", field_name)
    return password
