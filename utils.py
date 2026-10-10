"""
Utility functions for the MFI application.
"""
import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal

# Day and month mappings
DAYS = {1: 'Monday', 2: 'Tuesday', 3: 'Wednesday', 4: 'Thursday', 
        5: 'Friday', 6: 'Saturday', 7: 'Sunday'}
MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


def add_months(d, n):
    """Add n months to date d, handling month-end dates properly."""
    month = d.month - 1 + n
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return d.replace(year=year, month=month, day=day)


def next_business_day(d, holidays=None):
    """
    Get next business day (skip weekends and holidays).
    
    Args:
        d: Starting date
        holidays: List of holiday dates to skip
    
    Returns:
        Next business day as date
    """
    holidays = holidays or []
    d = d + timedelta(days=1)
    while d.weekday() >= 5 or d in holidays:  # 5=Saturday, 6=Sunday
        d = d + timedelta(days=1)
    return d


def is_holiday(d, holidays):
    """Check if date is a holiday."""
    return d in holidays


def fmt_currency(v):
    """Format value as currency with 2 decimal places."""
    if v is None:
        return ''
    if isinstance(v, Decimal):
        return f'{v:,.2f}'
    try:
        return f'{float(v):,.2f}'
    except (ValueError, TypeError):
        return str(v)


def fmt_date(v, format='%d %b %Y'):
    """Format date value."""
    if not v:
        return ''
    if hasattr(v, 'strftime'):
        return v.strftime(format)
    try:
        return datetime.strptime(str(v)[:10], '%Y-%m-%d').strftime(format)
    except Exception:
        return str(v)[:10]


def fmt_percent(v, decimals=2):
    """Format value as percentage."""
    if v is None:
        return ''
    try:
        return f'{float(v):.{decimals}f}%'
    except (ValueError, TypeError):
        return str(v)


def calculate_age(birth_date):
    """Calculate age from birth date."""
    today = date.today()
    if isinstance(birth_date, str):
        birth_date = datetime.strptime(birth_date[:10], '%Y-%m-%d').date()
    return today.year - birth_date.year - (
        (today.month, today.day) < (birth_date.month, birth_date.day)
    )


def parse_decimal(value, default=0):
    """Safely parse a value to Decimal."""
    if value is None or value == '':
        return Decimal(str(default))
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(str(default))


def calculate_loan_metrics(disbursed_amount, interest_rate, total_installments):
    """
    Calculate loan metrics.
    
    Args:
        disbursed_amount: Amount disbursed
        interest_rate: Interest rate as percentage
        total_installments: Number of installments
    
    Returns:
        dict with total_due and installment_amount
    """
    disbursed = parse_decimal(disbursed_amount)
    rate = parse_decimal(interest_rate)
    total_due = disbursed + (disbursed * rate / 100)
    installment = total_due / total_installments if total_installments > 0 else Decimal(0)
    
    return {
        'total_due': total_due,
        'installment_amount': installment,
        'total_interest': total_due - disbursed
    }


def sanitize_string(s, max_length=None):
    """Sanitize string input."""
    if not isinstance(s, str):
        s = str(s)
    s = s.strip()
    # Remove potentially dangerous characters
    s = s.replace('\x00', '')  # Null bytes
    s = s.replace('\r', '')    # Carriage returns
    if max_length:
        s = s[:max_length]
    return s


def safe_int(value, default=0):
    """Safely convert value to int."""
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def safe_float(value, default=0.0):
    """Safely convert value to float."""
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def split_flat_repayment(disbursed_amount, interest_rate, payment_amount):
    """Split a flat-rate loan repayment into principal and interest portions.

    The app uses flat interest: total repayable = principal + principal*rate%.
    A repayment is split proportionally across principal and interest so GL postings
    remain consistent for partial payments, full payments, and foreclosure offsets.
    """
    disbursed = parse_decimal(disbursed_amount)
    rate = parse_decimal(interest_rate)
    payment = parse_decimal(payment_amount)
    if payment <= 0:
        return {'principal': Decimal('0.00'), 'interest': Decimal('0.00')}
    total_due = disbursed + (disbursed * rate / 100)
    if total_due <= 0:
        return {'principal': payment.quantize(Decimal('0.01')), 'interest': Decimal('0.00')}
    principal = (payment * disbursed / total_due).quantize(Decimal('0.01'))
    interest = (payment - principal).quantize(Decimal('0.01'))
    return {'principal': principal, 'interest': interest}


def allocate_fifo_repayment(schedule_rows, payment_amount):
    """Allocate repayment to earliest unpaid installments first.

    schedule_rows should contain dictionaries with id/installment_amount/paid_amount.
    Returns allocation rows without mutating input, suitable for database updates or tests.
    """
    remaining = parse_decimal(payment_amount)
    allocations = []
    for row in schedule_rows:
        if remaining <= 0:
            break
        inst = parse_decimal(row.get('installment_amount'))
        paid = parse_decimal(row.get('paid_amount'))
        due = max(Decimal('0.00'), inst - paid)
        if due <= 0:
            continue
        applied = min(remaining, due).quantize(Decimal('0.01'))
        new_paid = (paid + applied).quantize(Decimal('0.01'))
        status = 1 if new_paid >= inst else 2
        allocations.append({
            'id': row.get('id'),
            'installment_no': row.get('installment_no'),
            'applied': applied,
            'new_paid': new_paid,
            'status': status,
        })
        remaining = (remaining - applied).quantize(Decimal('0.01'))
    return allocations


# ─────────────────────────────────────────────────────────────────────────────
# Ledger-safe loan money helpers (Decimal only)
# ─────────────────────────────────────────────────────────────────────────────
CENT = Decimal('0.01')


def money(value):
    """Parse any value to a Decimal rounded to the cent (banker-safe HALF_UP)."""
    from decimal import ROUND_HALF_UP
    return parse_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def loan_total_due(disbursed_amount, service_charge=None, interest_rate=None):
    """Contractual amount repayable on a flat loan.

    The app stores the flat interest as `service_charge` (outstanding at
    disbursement = disbursed + service_charge). Older/imported rows may have
    service_charge = 0 with only interest_rate set, so fall back to the rate.
    """
    disbursed = money(disbursed_amount)
    sc = money(service_charge)
    if sc > 0:
        return disbursed + sc
    rate = parse_decimal(interest_rate)
    return money(disbursed + disbursed * rate / 100)


def split_repayment(amount, disbursed_amount, total_due):
    """Split a repayment proportionally into principal and interest.

    Same policy as split_flat_repayment, but driven by the loan's actual
    contractual total_due rather than recomputing it from the rate.
    """
    amt = money(amount)
    disbursed = money(disbursed_amount)
    total = money(total_due)
    if amt <= 0:
        return {'principal': Decimal('0.00'), 'interest': Decimal('0.00')}
    if total <= 0 or disbursed <= 0:
        return {'principal': amt, 'interest': Decimal('0.00')}
    principal = min(amt, money(amt * disbursed / total))
    return {'principal': principal, 'interest': amt - principal}


def principal_remaining(outstanding, disbursed_amount, total_due):
    """Principal still carried in loans receivable under proportional recognition."""
    out = money(outstanding)
    if out <= 0:
        return Decimal('0.00')
    return split_repayment(out, disbursed_amount, total_due)['principal']


def settlement_split(amount, principal_left):
    """Early settlement / foreclosure: clear principal first, the rest is interest.

    Returns principal, interest and any principal shortfall (a loss) when the
    settlement is less than the principal still owed. Interest that is waived
    was never recognised, so it needs no entry.
    """
    amt = money(amount)
    p_left = money(principal_left)
    principal = min(amt, p_left)
    return {
        'principal': principal,
        'interest': amt - principal,
        'principal_shortfall': p_left - principal,
    }
