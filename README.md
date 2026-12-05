# MFI Application - Microfinance Institution Management System

A comprehensive Flask-based application for managing microfinance institutions, including member management, group lending, individual loans, savings accounts, and accounting operations.

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [System Requirements](#system-requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Running the Application](#running-the-application)
- [Architecture](#architecture)
- [Security](#security)
- [Testing](#testing)
- [Database Schema](#database-schema)
- [Troubleshooting](#troubleshooting)

## Overview

The MFI Application is designed to streamline operations for microfinance institutions. It supports:

- **Member Management**: Register and manage member profiles including photos, documents, and personal information
- **Group Lending**: Create lending groups with meeting schedules and collective fund management
- **Individual Lending**: Support for individual loans with flexible repayment schedules
- **Savings Accounts**: Manage savings programs with interest calculations
- **Collections**: Track loan repayments with automatic installment scheduling
- **Accounting**: General ledger, journal entries, and trial balance reports
- **Reporting**: Comprehensive reports on collections, portfolio at risk (PAR), member admission, and overdue analysis

## Features

### Core Functionality

✅ **Multi-role Access Control**
- Admin: Full system access
- Manager: Operational oversight
- Staff: Daily operations
- Program Officers: Field staff with member scope restrictions

✅ **Loan Management**
- Group and individual lending programs
- Customizable interest rates and durations
- Weekly/monthly/custom repayment frequencies
- Automatic overdue tracking
- Insurance calculations
- Loan foreclose capability

✅ **Member Management**
- Comprehensive member profiles
- Photo storage and management
- Admission/closure tracking
- Member statements and transaction history

✅ **Financial Operations**
- Working day management (open/close operations)
- Holiday calendar
- Daily collections tracking
- Fee transactions and group fund management

✅ **Accounting**
- Chart of accounts setup
- Journal entry posting
- Trial balance reports
- Automatic balance calculations

### Security Features

- **Environment-based Configuration**: Credentials stored in `.env` files, not in code
- **Parameterized Queries**: All database queries use parameterized statements to prevent SQL injection
- **Session Management**: Secure session handling with HTTPONLY cookies
- **Audit Logging**: Complete audit trail of all user actions
- **Error Handling**: Comprehensive error handling with user-friendly messages
- **Input Validation**: All user inputs validated before database operations

## System Requirements

- **Operating System**: Windows Server 2012 R2 or later (with SQL Server support)
- **Python**: 3.8 or later
- **SQL Server**: SQL Server 2012 or later with ODBC driver 17
- **Disk Space**: 500MB minimum
- **RAM**: 2GB minimum

## Installation

### Step 1: Clone or Download the Application

```bash
cd C:\path\to\mfi_app
```

### Step 2: Create Python Virtual Environment

```bash
python -m venv venv
.\venv\Scripts\Activate.ps1
```

### Step 3: Install Dependencies

```bash
pip install -r requirements.txt
```

### Step 4: Configure Environment

Copy the example environment file:

```bash
copy .env.example .env
```

Edit `.env` with your environment-specific settings:

```
DB_SERVER=your_server_name
DB_DATABASE=MFI
FLASK_SECRET_KEY=your-secret-key-here
FLASK_ENV=development
```

### Step 5: Create Database

```bash
python setup_db.py
```

This will:
1. Create the MFI database
2. Create all required tables
3. Seed default data (programs, accounts, admin user)
4. Default admin credentials: `admin` / `admin123` (you must change it at first login)

### Forgotten Admin Password

Passwords are stored as one-way hashes and cannot be recovered, but they can be
reset on the server. The reset also clears lockouts and requires a change at
next login:

```bash
# See which accounts exist and which still use the default admin123
reset_password.bat --list

# Set a random temporary password (printed once) for the admin account
reset_password.bat admin --generate

# Other company database
reset_password.bat admin --generate --env-file companies/blissone/.env.cloud
```

Use `--activate` if the account was deactivated. The same options work without
the `.bat` wrapper: `python reset_user_password.py --help`.

### Step 6: Verify Setup

```bash
python run.py
```

Navigate to `http://localhost:5000` in your browser.

## Configuration

### Environment Variables

The application uses environment variables defined in `.env`. Key variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `DB_SERVER` | `.` | SQL Server instance name |
| `DB_DATABASE` | `MFI` | Database name |
| `FLASK_SECRET_KEY` | `dev-secret-key` | Flask session secret (change in production) |
| `FLASK_ENV` | `development` | Environment (development/production/testing) |
| `FLASK_DEBUG` | `False` | Enable Flask debug mode |
| `SESSION_LIFETIME_MINUTES` | `60` | Idle minutes before the user must log in again |
| `TRUST_PROXY_HEADERS` | `False` | Trust `X-Forwarded-*` (only behind Caddy/nginx) |
| `LOG_LEVEL` | `INFO` | Logging level (DEBUG/INFO/WARNING/ERROR) |
| `LOG_FILE` | `logs/mfi_app.log` | Log file path |
| `APP_HOST` | `0.0.0.0` | Server host |
| `APP_PORT` | `5000` | Server port |

### Production Configuration

For production deployment:

1. Set `FLASK_ENV=production`
2. Generate a strong `FLASK_SECRET_KEY`:
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
3. Set `SESSION_COOKIE_SECURE=True`
4. Use a production WSGI server (Gunicorn, uWSGI)
5. Configure firewall rules to restrict access
6. Enable HTTPS

## Running the Application

### Office LAN (recommended)

```bat
start_office_server.bat
```

This runs Waitress in production mode (no Flask debugger, no auto-reload).
`start.bat` does the same. The app will start on `http://localhost:5000`.

For phone camera capture over HTTPS:

```bat
start_phone_https.bat
```

### Development Mode

```bash
python run.py
```

Or with the batch script:

```bat
run.bat
```

If `APP_HOST` is not loopback (`127.0.0.1`/`localhost`), the launcher
automatically disables Flask debug mode, because the interactive debugger
would otherwise be reachable from the network.

Environment variables set by a `.bat` launcher or by the OS take precedence
over `.env`. Set `MFI_ENV_OVERRIDE=true` only if you deliberately want the
file to win.

### Production Mode

```bash
set FLASK_ENV=production
gunicorn -w 4 -b 0.0.0.0:5000 app:app
```

Production refuses to start if `FLASK_SECRET_KEY` is empty or still the
development default.

## Architecture

### Directory Structure

```
mfi_app/
├── app.py                 # Main application factory
├── config.py             # Configuration management
├── db.py                 # Database helpers with error handling
├── logger_config.py      # Logging configuration
├── validators.py         # Input validation and decorators
├── utils.py              # Utility functions
├── routes/               # Route handlers
│   ├── __init__.py
│   ├── auth.py
│   ├── members.py
│   ├── loans.py
│   ├── savings.py
│   ├── accounts.py
│   ├── reports.py
│   ├── working_day.py
│   └── admin.py
├── templates/            # HTML templates
├── static/               # CSS, JS, images
├── tests/                # Unit and integration tests
├── logs/                 # Application logs
├── requirements.txt      # Python dependencies
├── setup_db.py          # Database initialization
├── run.py               # Application entry point
└── .env.example         # Example environment file
```

### Key Components

**app.py**
- Flask application factory
- Global error handlers (404, 500, 403)
- Template filters and context processors
- Schema migrations

**config.py**
- Environment-based configuration
- Support for development, testing, and production configs
- Centralized settings management

**db.py**
- Per-request database connection with retry on transient timeouts
- Query helpers (rows, row, scalar, execute, insert)
- Request-level unit of work so sub-ledger and GL changes commit atomically
- Transaction management with automatic rollback
- Comprehensive error handling and logging

**validators.py**
- Input validation functions
- Custom decorators for authentication and authorization
- Error response formatting
- Standardized error messages

**utils.py**
- Date utilities and month calculations
- Currency and date formatting
- Loan metrics calculations
- Safe type conversion helpers

## Security

### Best Practices Implemented

1. **No Hardcoded Credentials**
   - All credentials in `.env` file
   - Different configs for dev/test/production

2. **Parameterized Queries**
   - All database queries use parameterized statements
   - Built-in SQL injection protection

3. **Session Security**
   - HTTPONLY cookies (not accessible via JavaScript)
   - SAMESITE cookies (CSRF protection)
   - Session timeout management

4. **Audit Logging**
   - All user actions logged with timestamp
   - Includes username, action, and details
   - Accessible via admin audit page

5. **Error Handling**
   - Sensitive error details hidden from users
   - Detailed logging for debugging
   - User-friendly error messages

6. **Input Validation**
   - All user inputs validated before processing
   - Type checking and range validation
   - Sanitization of string inputs

### Security Recommendations

- ✅ Change default admin password on first login
- ✅ Use strong database passwords
- ✅ Enable HTTPS in production
- ✅ Implement rate limiting on login attempts
- ✅ Regular security audits of audit logs
- ✅ Keep dependencies updated
- ✅ Implement backup and disaster recovery

## Testing

### Running Tests

```bash
pytest tests/
```

### Running Tests with Coverage

```bash
pytest --cov=. tests/
```

### Test Structure

```
tests/
├── __init__.py
├── conftest.py           # Pytest fixtures and configuration
├── test_utils.py         # Tests for utility functions
├── test_validators.py    # Tests for validation functions
└── test_routes/          # Route handler tests (to be added)
```

### Writing Tests

Example test:

```python
def test_add_months():
    from utils import add_months
    from datetime import date
    
    d = date(2024, 1, 15)
    result = add_months(d, 3)
    assert result == date(2024, 4, 15)
```

## Database Schema

### Core Tables

**users**
- id (INT, PK)
- username (VARCHAR, UNIQUE)
- password_hash (VARCHAR)
- full_name (VARCHAR)
- role (VARCHAR: admin/manager/staff/officer)
- is_active (BIT)
- officer_id (INT, FK to program_officers)

**members**
- id (INT, PK)
- group_id (INT, FK nullable)
- name (VARCHAR)
- national_id (VARCHAR)
- date_of_birth (DATE)
- admission_date (DATE)
- status (INT: 0=inactive, 1=active)
- photo (VARCHAR, optional)

**loan_accounts**
- id (INT, PK)
- member_id (INT, FK)
- group_id (INT, FK nullable)
- program_id (INT, FK)
- disbursed_amount (DECIMAL)
- interest_rate (DECIMAL)
- status (INT: 1=active, 2=completed)
- outstanding (DECIMAL)
- overdue_amount (DECIMAL)

**loan_schedule**
- id (INT, PK)
- loan_id (INT, FK)
- installment_no (INT)
- due_date (DATE)
- installment_amount (DECIMAL)
- paid_amount (DECIMAL)
- status (INT: 0=pending, 1=paid, 2=partial)

**savings_accounts**
- id (INT, PK)
- member_id (INT, FK)
- program_id (INT, FK)
- balance (DECIMAL)
- status (INT)

**working_days**
- id (INT, PK)
- date (DATE, UNIQUE)
- status (INT)
- opened_by, closed_by (VARCHAR)

See `setup_db.py` for complete schema.

### Existing databases (indexes)

New databases get the performance indexes automatically. For a database that
was created before 2026-12, run once during a quiet period:

```bat
apply_indexes.bat
```

It is idempotent and only adds missing indexes.

## Troubleshooting

### Common Issues

**Issue**: `pyodbc.DatabaseError: ('IM002', '[IM002]...')`
- **Cause**: SQL Server ODBC driver not installed
- **Solution**: Install "ODBC Driver 17 for SQL Server" from Microsoft

**Issue**: Database connection fails
- **Cause**: Database not created or connection string incorrect
- **Solution**: Run `python setup_db.py` to create database

**Issue**: "Administrator access required" error
- **Cause**: Logged-in user doesn't have admin role
- **Solution**: Change user role in database or login as admin

**Issue**: Logs not appearing
- **Cause**: `logs/` directory doesn't exist
- **Solution**: Manually create `logs/` directory or app will create on startup

**Issue**: Templates not found
- **Cause**: Running from wrong directory
- **Solution**: Ensure you're in the `mfi_app` root directory when running

### Debug Mode

Enable detailed logging:

```bash
export LOG_LEVEL=DEBUG
export FLASK_DEBUG=True
python run.py
```

View logs:

```bash
tail -f logs/mfi_app.log
```

### Database Issues

Reset database (WARNING: deletes all data):

```bash
python setup_db.py
```

Check database connection:

```bash
python -c "from db import get_db; conn = get_db(); print('Connected successfully'); conn.close()"
```

## Support

For issues, questions, or feature requests, please:

1. Check logs in `logs/mfi_app.log`
2. Enable DEBUG logging for more details
3. Consult the troubleshooting section
4. Contact development team with error details

## License

[Your License Here]

## Changelog

### v2.0.0 (Current - Refactored)
- ✅ Moved credentials to environment variables
- ✅ Improved error handling across all routes
- ✅ Added comprehensive logging
- ✅ Reorganized code structure
- ✅ Added input validation framework
- ✅ Added pytest test framework
- ✅ Improved security with parameterized queries
- ✅ Added error template pages
- ✅ Better configuration management

### v1.0.0 (Original)
- Initial release with core functionality

---

**Last Updated**: June 2, 2026
**Current Version**: 2.0.0
