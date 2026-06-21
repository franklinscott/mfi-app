# MFI Application - Developer Quick Reference

## Quick Start

### Setup (First Time)
```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Create database
python setup_db.py

# 3. Configure environment (if needed)
# Edit .env with your settings

# 4. Run application
python run.py
```

### Daily Development
```bash
# Start the app
python run.py

# Run tests
pytest tests/

# View logs
tail -f logs/mfi_app.log

# Restart after changes (auto-reload enabled in debug mode)
```

---

## Project Structure

```
mfi_app/
├── app.py                 # Main Flask app - entry point
├── config.py             # Configuration management
├── db.py                 # Database helpers and transactions
├── logger_config.py      # Logging setup
├── validators.py         # Input validation framework
├── utils.py              # Utility functions
├── run.py               # Application runner
├── routes/              # Route handlers
│   ├── auth.py
│   ├── members.py
│   ├── loans.py
│   ├── savings.py
│   ├── accounts.py
│   ├── reports.py
│   ├── working_day.py
│   └── admin.py
├── templates/           # HTML templates
├── static/             # CSS, JS, images
├── tests/              # Test suite
├── logs/               # Application logs
├── .env               # Environment config (local dev)
├── .env.example       # Config template
├── requirements.txt   # Dependencies
├── README.md         # Full documentation
├── IMPROVEMENTS.md   # Technical improvements
└── EXECUTION_SUMMARY.md # Project completion summary
```

---

## Adding New Routes

### Step 1: Create Route Module
`routes/myfeature.py`:
```python
from flask import Blueprint, render_template, request, redirect, session, flash
from db import rows, execute, insert
from validators import login_required, handle_database_error
from logger_config import get_logger

logger = get_logger(__name__)

# Create blueprint (name must match in route handlers)
@app.route('/myfeature')
@login_required
@handle_database_error
def myfeature():
    """Handle myfeature."""
    try:
        data = rows("SELECT * FROM my_table")
        return render_template('myfeature.html', data=data)
    except ValidationError as e:
        flash(e.message, 'warning')
        return redirect(url_for('dashboard'))
```

### Step 2: Import in app.py
Already done! Routes imported automatically in `app.py`:
```python
from routes import auth, members, loans, ...
```

### Step 3: Create Template
`templates/myfeature.html`:
```html
{% extends "base.html" %}
{% block content %}
<!-- Your template -->
{% endblock %}
```

---

## Database Operations

### Simple Query
```python
from db import row, rows, scalar, execute, insert

# Get one row
user = row("SELECT * FROM users WHERE id=?", (user_id,))

# Get multiple rows
users = rows("SELECT * FROM users WHERE role=?", ('admin',))

# Get single value
count = scalar("SELECT COUNT(*) FROM users")

# Insert/Update/Delete
execute("UPDATE users SET is_active=1 WHERE id=?", (user_id,))

# Insert and get new ID
new_id = insert("INSERT INTO users(username, password_hash) VALUES(?,?)", 
                (username, hash))
```

### With Transaction
```python
from db import db_transaction, _insert_c, _execute_c

try:
    with db_transaction() as conn:
        # Multiple operations in one transaction
        new_id = _insert_c(conn, "INSERT INTO members...", params)
        _execute_c(conn, "UPDATE groups SET...", params)
        # Auto-commits if no exception
except DatabaseError as e:
    logger.error(f"Transaction failed: {e}")
    # Auto-rolled back
```

---

## Input Validation

### Basic Validation
```python
from validators import (
    validate_not_empty, validate_positive_number,
    validate_email, validate_integer, ValidationError
)

try:
    name = validate_not_empty(request.form.get('name'), 'Name')
    amount = validate_positive_number(request.form.get('amount'), 'Amount')
    email = validate_email(request.form.get('email'), 'Email')
except ValidationError as e:
    flash(e.message, 'warning')
    return redirect(url_for('mypage'))
```

### Custom Validation
```python
from validators import ValidationError

def validate_loan_amount(amount, program_id):
    """Custom validation for loan amount."""
    program = row("SELECT * FROM programs WHERE id=?", (program_id,))
    if not program:
        raise ValidationError("Program not found", "program")
    
    max_amount = program.get('max_loan_amount')
    if amount > max_amount:
        raise ValidationError(f"Amount exceeds max {max_amount}", "amount")
    
    return amount
```

---

## Error Handling

### In Routes
```python
from validators import handle_database_error
from db import DatabaseError

@app.route('/myroute')
@handle_database_error  # Catches DatabaseError and ValidationError
def myroute():
    try:
        # Your code here
        pass
    except ValidationError as e:
        flash(e.message, 'warning')
        return redirect(url_for('dashboard'))
```

### Custom Error Response
```python
from validators import error_response, success_response

@app.route('/api/data')
def api_endpoint():
    try:
        data = rows("SELECT * FROM table")
        return success_response("Data retrieved", data={'rows': data})
    except Exception as e:
        logger.error(f"API error: {e}")
        return error_response("Failed to retrieve data", 500)
```

---

## Logging

### In Your Code
```python
from logger_config import get_logger

logger = get_logger(__name__)

# Different log levels
logger.debug("Detailed info for debugging")
logger.info("General info messages")
logger.warning("Warning messages")
logger.error("Error messages")
logger.exception("Exception with traceback")

# Structured logging
logger.info(f"User {user_id} logged in from {request.remote_addr}")
```

### View Logs
```bash
# Real-time logs
tail -f logs/mfi_app.log

# Last 100 lines
tail -n 100 logs/mfi_app.log

# Search for errors
grep ERROR logs/mfi_app.log

# Search for user action
grep "username" logs/mfi_app.log
```

---

## Common Utilities

### Formatting
```python
from utils import fmt_currency, fmt_date, calculate_age

# Currency
amount_str = fmt_currency(1000.50)  # "1,000.50"

# Date
date_str = fmt_date(datetime.now())  # "02 Jun 2024"

# Age
age = calculate_age(date(1990, 5, 15))  # 33 or 34
```

### Calculations
```python
from utils import calculate_loan_metrics, add_months, parse_decimal

# Loan metrics
metrics = calculate_loan_metrics(
    disbursed_amount=1000,
    interest_rate=20,
    total_installments=50
)
# Returns: {total_due, installment_amount, total_interest}

# Add months (handles month-end dates)
future_date = add_months(date.today(), 3)

# Safe conversion
amount = parse_decimal(user_input, default=0)
count = safe_int(user_input, default=1)
```

---

## Testing

### Run Tests
```bash
# All tests
pytest tests/

# With verbose output
pytest tests/ -v

# With coverage
pytest --cov=. tests/

# Specific test file
pytest tests/test_utils.py

# Specific test
pytest tests/test_utils.py::TestFormatting::test_fmt_currency_decimal
```

### Write Tests
```python
import pytest
from utils import fmt_currency

class TestFormatting:
    def test_fmt_currency(self):
        result = fmt_currency(1000.50)
        assert result == '1,000.50'
    
    def test_fmt_currency_none(self):
        result = fmt_currency(None)
        assert result == ''
```

---

## Configuration

### Environment Variables
Create/edit `.env`:
```
FLASK_ENV=development
FLASK_DEBUG=True
LOG_LEVEL=DEBUG
DB_SERVER=your_server
```

### Accessing Config
```python
from config import get_config

config = get_config()
debug = config.DEBUG
port = config.APP_PORT
db_conn = config.DB_CONNECTION_STRING
```

---

## Common Tasks

### Add a Column to Table
1. Add migration in `_ensure_schema()` in `app.py`
2. Test it runs without error
3. Verify in database

### Change Log Level
Edit `.env`:
```
LOG_LEVEL=DEBUG   # More detailed
LOG_LEVEL=INFO    # Standard
LOG_LEVEL=ERROR   # Errors only
```

### Reset Database
```bash
python setup_db.py   # WARNING: Deletes all data!
```

### Test Database Connection
```bash
python -c "from db import get_db; c = get_db(); print('Connected'); c.close()"
```

### Create Admin User
```bash
python -c "
from db import insert
from werkzeug.security import generate_password_hash
insert('INSERT INTO users(username,password_hash,full_name,role) VALUES(?,?,?,?)',
       ('admin', generate_password_hash('password'), 'Admin', 'admin'))
"
```

---

## Troubleshooting

### App won't start
```bash
# Check Python version
python --version  # Should be 3.8+

# Check dependencies
pip list | grep -E "flask|pyodbc|dotenv"

# Test app import
python -c "import app; print('OK')"
```

### Database connection error
```bash
# Check ODBC driver
python -c "import pyodbc; print(pyodbc.drivers())"

# Test connection
python -c "from db import get_db; c = get_db(); print('OK'); c.close()"
```

### Tests failing
```bash
# Install pytest
pip install pytest pytest-flask

# Run with verbose output
pytest tests/ -v

# Check Python path
python -c "import sys; print(sys.path)"
```

---

## Useful Commands

```bash
# Show all available routes
flask routes

# Generate secret key
python -c "import secrets; print(secrets.token_urlsafe(32))"

# Count lines of code
find . -name "*.py" -type f ! -path "./venv/*" | xargs wc -l

# Find all TODOs
grep -r "TODO" --include="*.py" .

# Find all database queries
grep -r "SELECT\|INSERT\|UPDATE\|DELETE" --include="*.py" routes/

# Test specific module import
python -c "from routes import auth; print('auth imported')"
```

---

## Performance Tips

1. **Use scalar() for COUNT queries** - Faster than rows()
2. **Add indexes** on frequently queried columns (member_id, group_id, loan_id)
3. **Use pagination** for large result sets
4. **Cache working day** - It's queried on every page
5. **Profile slow queries** - Use Log Level DEBUG and review logs
6. **Consider connection pooling** - Already enabled in config

---

## Best Practices

- ✅ Always validate user input
- ✅ Always log important operations
- ✅ Always use parameterized queries
- ✅ Always handle DatabaseError
- ✅ Always test before committing
- ✅ Always document your code
- ✅ Use meaningful variable names
- ✅ Keep functions small and focused
- ✅ Use transactions for multi-step operations
- ✅ Never trust user input

---

## Key Files to Know

| File | Purpose | When to Edit |
|------|---------|--------------|
| `config.py` | Configuration | Add new config options |
| `db.py` | Database access | Never modify queries |
| `validators.py` | Input validation | Add new validators |
| `utils.py` | Shared utilities | Add utility functions |
| `app.py` | Main app | Add error handlers, routes |
| `routes/*.py` | Endpoints | Implement features |
| `templates/*.html` | UI | Design pages |
| `.env` | Environment | Local configuration |

---

**Last Updated**: June 2, 2026  
**Version**: 2.0.0
