"""Ledger-integrity tests: Decimal money helpers, reconciliation checks and
the request unit of work. None of these need SQL Server."""
import sys
import types
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

# db.py imports pyodbc; provide a stand-in when the driver is not installed.
if 'pyodbc' not in sys.modules:
    try:
        import pyodbc  # noqa: F401
    except ImportError:
        fake = types.ModuleType('pyodbc')
        class _DBErr(Exception):
            pass
        fake.DatabaseError = _DBErr
        fake.connect = lambda *a, **k: None
        sys.modules['pyodbc'] = fake

from utils import loan_total_due, split_repayment, principal_remaining, settlement_split, money  # noqa: E402
import ledger_reconcile as lr  # noqa: E402


# ── Money helpers ────────────────────────────────────────────────────────────

def test_total_due_uses_service_charge_then_rate():
    assert loan_total_due(8000, 1600, 20) == Decimal('9600.00')
    # Individual loan where the service charge differs from rate x principal:
    assert loan_total_due(5000, 900, 20) == Decimal('5900.00')
    # Old/imported row with no service charge falls back to the rate
    assert loan_total_due(8000, 0, 20) == Decimal('9600.00')


def test_split_never_loses_a_pesewa():
    for amt in ('400', '0.01', '333.33', '9600', '1234.57'):
        s = split_repayment(amt, 8000, 9600)
        assert s['principal'] + s['interest'] == money(amt)


def test_split_matches_existing_policy():
    s = split_repayment(400, 8000, 9600)
    assert (s['principal'], s['interest']) == (Decimal('333.33'), Decimal('66.67'))


def test_writeoff_principal_only():
    # 8,000 @ 20% flat, 10 of 24 paid -> 5,600 outstanding
    assert principal_remaining(5600, 8000, 9600) == Decimal('4666.67')


def test_settlement_principal_first_and_shortfall():
    s = settlement_split(5000, Decimal('4666.67'))
    assert s == {'principal': Decimal('4666.67'), 'interest': Decimal('333.33'),
                 'principal_shortfall': Decimal('0.00')}
    s = settlement_split(4000, Decimal('4666.67'))
    assert s['principal'] == Decimal('4000.00')
    assert s['interest'] == Decimal('0.00')
    assert s['principal_shortfall'] == Decimal('666.67')


# ── Reconciliation checks ────────────────────────────────────────────────────

def _loan(**kw):
    base = dict(id=1, status=1, outstanding=5600, disbursed_amount=8000, interest_rate=20,
                service_charge=1600, loan_type='GROUP', write_off_amount=None)
    base.update(kw)
    return base


def test_control_totals_detect_dropped_withdrawal():
    savings = [dict(id=12, member_id=1, balance=Decimal('0'), is_security=0)]
    # Deposit 100, then two withdrawals of 50 - GL only recorded one of them.
    gl = [
        dict(code='2001', debit=0, credit=100),
        dict(code='2001', debit=50, credit=0),
    ]
    res = lr.check_control_totals(savings, [], None, gl)
    sav = [r for r in res if r['gl_code'] == '2001'][0]
    assert sav['status'] == 'MISMATCH'
    assert sav['difference'] == Decimal('-50.00')


def test_savings_postings_flags_the_day():
    txns = [
        dict(account_id=12, trans_date='2026-09-01', debit=0, credit=100, description='Individual deposit'),
        dict(account_id=12, trans_date='2026-09-02', debit=50, credit=0, description='Individual withdrawal'),
        dict(account_id=12, trans_date='2026-09-02', debit=50, credit=0, description='Individual withdrawal'),
    ]
    gl = [
        dict(reference='SAV12', entry_date='2026-09-01', code='2001', debit=0, credit=100),
        dict(reference='SAV12', entry_date='2026-09-02', code='2001', debit=50, credit=0),
    ]
    out = lr.check_savings_postings(txns, gl)
    assert len(out) == 1 and out[0]['date'] == '2026-09-02' and out[0]['difference'] == Decimal('-50.00')


def test_loan_gl_detects_old_writeoff_and_foreclosure_residue():
    loans = [
        _loan(id=1, status=3, outstanding=0, write_off_amount=5600),
        _loan(id=2, status=2, outstanding=0),
    ]
    lines = [
        # Loan 1: disbursed 8000, repaid principal 3333.33, old write-off credited 5600
        dict(reference='LN1-T1', code='1101', debit=8000, credit=0),
        dict(reference='LN1-T2', code='1101', debit=0, credit=Decimal('3333.33')),
        dict(reference='WO1', code='1101', debit=0, credit=5600),
        # Loan 2: foreclosed with proportional split, 500 principal left behind
        dict(reference='LN2-T1', code='1101', debit=8000, credit=0),
        dict(reference='LN2', code='1101', debit=0, credit=7500),
        # A journal with no loan reference (e.g. opening balance import)
        dict(reference='OPENING', code='1101', debit=1000, credit=0),
    ]
    per_loan, unattributed, orphan = lr.check_loan_gl(loans, lines)
    by_id = {r['loan_id']: r for r in per_loan}
    assert by_id[1]['difference'] == Decimal('-933.33')
    assert by_id[2]['difference'] == Decimal('500.00')
    assert unattributed == Decimal('1000.00')
    assert orphan == []


def test_loan_ref_parsing_does_not_confuse_ids():
    assert lr.parse_loan_ref('LN1') == 1
    assert lr.parse_loan_ref('LN10-T5') == 10
    assert lr.parse_loan_ref('LN1-FC') == 1
    assert lr.parse_loan_ref('WO7') == 7
    assert lr.parse_loan_ref('LNX') is None
    assert lr.parse_savings_ref('SAV3-T9') == 3


def test_writeoff_check_uses_posted_gl():
    loans = [_loan(id=1, status=3, outstanding=0, write_off_amount=5600),
             _loan(id=2, status=3, outstanding=0, write_off_amount=5600)]
    bd = [dict(reference='WO1', code='5202', debit=5600, credit=0),               # old logic
          dict(reference='WO2', code='5202', debit=Decimal('4666.67'), credit=0)]  # fixed logic
    out = {r['loan_id']: r for r in lr.check_writeoffs(loans, bd)}
    assert out[1]['interest_part_wrongly_expensed'] == Decimal('933.33')
    assert out[2]['interest_part_wrongly_expensed'] == Decimal('0.00')


def test_unbalanced_entry_found():
    entries = [dict(id=1, entry_date='2026-09-01', reference='X', description='d'),
               dict(id=2, entry_date='2026-09-01', reference='Y', description='d')]
    lines = {1: [dict(debit=100, credit=0), dict(debit=0, credit=100)],
             2: [dict(debit=100, credit=0)]}
    out = lr.check_unbalanced_entries(entries, lines)
    assert [r['entry_id'] for r in out] == [2]


# ── Request unit of work ─────────────────────────────────────────────────────

class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rowcount = 1
        self.description = None
    def execute(self, sql, params=()):
        if 'FAIL' in sql:
            raise sys.modules['pyodbc'].DatabaseError('boom')
        self.conn.statements.append(sql)
    def fetchone(self):
        return (1,)


class FakeConn:
    def __init__(self):
        self.statements, self.commits, self.rollbacks = [], 0, 0
    def cursor(self):
        return FakeCursor(self)
    def commit(self):
        self.commits += 1
    def rollback(self):
        self.rollbacks += 1


@pytest.fixture
def ctx():
    import flask
    import db
    app = flask.Flask('t')
    with app.test_request_context():
        conn = FakeConn()
        flask.g.db = conn
        yield db, conn


def test_outside_uow_each_execute_commits(ctx):
    db, conn = ctx
    db.execute("UPDATE a SET x=1")
    db.execute("UPDATE b SET x=1")
    assert conn.commits == 2


def test_uow_commits_once_at_end(ctx):
    db, conn = ctx
    db.begin_unit_of_work()
    db.execute("UPDATE savings_accounts SET balance=balance-1")
    db.insert("INSERT INTO journal_entries(entry_date) VALUES(?)", ('2026-09-01',))
    with db.db_transaction():
        db.execute("UPDATE loan_accounts SET outstanding=0")
    assert conn.commits == 0
    assert db.end_unit_of_work(commit=True) is True
    assert conn.commits == 1 and conn.rollbacks == 0


def test_uow_rolls_back_when_route_swallows_error(ctx):
    db, conn = ctx
    db.begin_unit_of_work()
    db.execute("UPDATE savings_accounts SET balance=balance-1")
    try:
        db.execute("FAIL insert journal")      # GL write fails...
    except db.DatabaseError:
        pass                                   # ...and the route carries on
    assert db.unit_of_work_failed()
    assert db.end_unit_of_work(commit=True) is False
    assert conn.commits == 0 and conn.rollbacks == 1


def test_nested_transactions_commit_only_outermost(ctx):
    db, conn = ctx
    with db.db_transaction() as c:
        with db.db_transaction():
            db._execute_c(c, "UPDATE x SET y=1")
        assert conn.commits == 0
    assert conn.commits == 1


def test_nested_failure_rolls_back_everything(ctx):
    db, conn = ctx
    with pytest.raises(Exception):
        with db.db_transaction() as c:
            db._execute_c(c, "UPDATE x SET y=1")
            with db.db_transaction():
                raise ValueError('posting failed')
    assert conn.commits == 0 and conn.rollbacks == 1


def test_required_accounts_check():
    accts = [dict(code=c, name=c, is_active=1) for c in lr.REQUIRED_GL_CODES if c != '5202']
    accts[0]['is_active'] = 0
    out = lr.check_required_accounts(accts)
    assert {r['gl_code'] for r in out} == {'5202', lr.REQUIRED_GL_CODES[0]}
