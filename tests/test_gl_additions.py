"""GL additions (2026-10-30): sub-ledger tags, report date filters,
year-end close and ledger health. None of these need SQL Server."""
import re
import sys
import types
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if 'pyodbc' not in sys.modules:
    try:
        import pyodbc  # noqa: F401
    except ImportError:
        fake = types.ModuleType('pyodbc')
        class _DBErr(Exception):
            pass
        fake.DatabaseError = _DBErr
        fake.Error = _DBErr
        fake.connect = lambda *a, **k: None
        sys.modules['pyodbc'] = fake

import app as appmod  # noqa: E402
import routes.accounts as acc  # noqa: E402


# ── Tags from posting references ─────────────────────────────────────────────

@pytest.mark.parametrize('ref,expected', [
    ('LN12-T5',   {'loan_id': 12, 'savings_account_id': None, 'member_id': None}),
    ('LN7-INS',   {'loan_id': 7,  'savings_account_id': None, 'member_id': None}),
    ('LN30',      {'loan_id': 30, 'savings_account_id': None, 'member_id': None}),
    ('WO44',      {'loan_id': 44, 'savings_account_id': None, 'member_id': None}),
    ('SAV9-T101', {'loan_id': None, 'savings_account_id': 9, 'member_id': None}),
    ('MEM3',      {'loan_id': None, 'savings_account_id': None, 'member_id': 3}),
    ('CONS-0001', {'loan_id': None, 'savings_account_id': None, 'member_id': None}),
    ('REV-LN12',  {'loan_id': None, 'savings_account_id': None, 'member_id': None}),
    ('',          {'loan_id': None, 'savings_account_id': None, 'member_id': None}),
    (None,        {'loan_id': None, 'savings_account_id': None, 'member_id': None}),
])
def test_tags_from_reference(ref, expected):
    assert appmod.gl_tags_from_reference(ref) == expected


def _fake_post_env(monkeypatch, tags_supported):
    inserted = []
    monkeypatch.setattr(appmod, 'assert_period_open', lambda d: None)
    monkeypatch.setattr(appmod, 'row', lambda sql, p=(): {'id': {'1001': 1, '1101': 2}[p[0]]})
    monkeypatch.setattr(appmod, 'journal_line_tags_supported', lambda: tags_supported)
    def fake_insert(sql, params):
        inserted.append((sql, params))
        return 99
    monkeypatch.setattr(appmod, 'insert', fake_insert)
    return inserted


def test_auto_post_tags_both_lines(monkeypatch):
    ins = _fake_post_env(monkeypatch, True)
    eid = appmod._auto_post('1001', '1101', '250.00', '2026-10-30', 'LN12-T5', 'Repayment')
    assert eid == 99
    lines = [p for sql, p in ins if 'journal_lines' in sql]
    assert len(lines) == 2
    for p in lines:
        assert p[-3:] == (12, None, None)
    assert lines[0][2] == Decimal('250.00') and lines[1][3] == Decimal('250.00')


def test_auto_post_explicit_tag_overrides_reference(monkeypatch):
    ins = _fake_post_env(monkeypatch, True)
    appmod._auto_post('1001', '1101', 10, '2026-10-30', 'LN12-T5', 'x', savings_account_id=4)
    lines = [p for sql, p in ins if 'journal_lines' in sql]
    assert lines[0][-3:] == (12, 4, None)


def test_auto_post_works_before_migration(monkeypatch):
    ins = _fake_post_env(monkeypatch, False)
    appmod._auto_post('1001', '1101', 10, '2026-10-30', 'LN12-T5', 'x')
    lines = [(sql, p) for sql, p in ins if 'journal_lines' in sql]
    assert all('loan_id' not in sql and len(p) == 5 for sql, p in lines)


# ── Report date filters ──────────────────────────────────────────────────────

BUGGY_JOIN = re.compile(r"LEFT JOIN journal_lines jl ON jl\.account_id=a\.id\s+"
                        r"LEFT JOIN journal_entries je ON je\.id=jl\.entry_id\s+AND")


@pytest.mark.parametrize('path', ['routes/accounts.py', 'routes/reports.py'])
def test_reports_do_not_ignore_date_filters(path):
    src = (ROOT / path).read_text(encoding='utf-8')
    assert not BUGGY_JOIN.search(src), 'date filter on a LEFT JOINed journal_entries is ignored'


def test_income_statement_ignores_closing_entries():
    src = (ROOT / 'routes/accounts.py').read_text(encoding='utf-8')
    body = src[src.index('def income_statement'):src.index('def balance_sheet')]
    assert body.count("NOT LIKE 'YECLOSE-%'") == 2


def test_balance_sheet_net_income_uses_income_type():
    src = (ROOT / 'routes/accounts.py').read_text(encoding='utf-8')
    body = src[src.index('def balance_sheet'):src.index('def accounting_reconciliation')]
    assert "'REVENUE'" not in body


# ── Year-end close ───────────────────────────────────────────────────────────

def _pl_rows():
    return [
        {'id': 10, 'code': '4001', 'name': 'Interest', 'type': 'INCOME', 'net_debit': Decimal('-10000.00')},
        {'id': 11, 'code': '4105', 'name': 'Insurance', 'type': 'INCOME', 'net_debit': Decimal('-500.00')},
        {'id': 20, 'code': '5101', 'name': 'Salaries', 'type': 'EXPENSE', 'net_debit': Decimal('6000.00')},
        {'id': 21, 'code': '5202', 'name': 'Bad debts', 'type': 'EXPENSE', 'net_debit': Decimal('1500.00')},
    ]


def test_year_pl_lines_signs(monkeypatch):
    monkeypatch.setattr(acc, 'rows', lambda sql, p=(): [dict(r) for r in _pl_rows()])
    lines = acc._year_pl_lines(2025)
    amounts = {l['code']: l['amount'] for l in lines}
    assert amounts == {'4001': Decimal('10000.00'), '4105': Decimal('500.00'),
                       '5101': Decimal('6000.00'), '5202': Decimal('1500.00')}


@pytest.fixture
def close_env(monkeypatch):
    posted = []
    monkeypatch.setattr(acc, 'rows', lambda sql, p=(): [dict(r) for r in _pl_rows()])
    monkeypatch.setattr(acc, '_active_year_close', lambda y: None)
    monkeypatch.setattr(acc, '_year_summaries', lambda: [])
    monkeypatch.setattr(acc, 'assert_period_open', lambda d: None)
    monkeypatch.setattr(acc, 'row', lambda sql, p=(): {'id': 30})
    monkeypatch.setattr(acc, 'request_or_consume_approval', lambda *a, **k: True)
    monkeypatch.setattr(acc, 'log_action', lambda *a, **k: None)

    class _Tx:
        def __enter__(self): return object()
        def __exit__(self, *a): return False
    monkeypatch.setattr(acc, 'db_transaction', lambda: _Tx())
    def fake_insert(c, sql, params):
        posted.append((sql, params))
        return 501
    monkeypatch.setattr(acc, '_insert_c', fake_insert)
    return posted


def _post_close(year):
    flask_app = appmod.app
    flask_app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    with flask_app.test_request_context('/accounts/year-end-close', method='POST',
                                        data={'year': str(year)}):
        from flask import session
        session['username'] = 'acct1'
        session['role'] = 'accountant'
        return acc.year_end_close.__wrapped__.__wrapped__() if hasattr(
            acc.year_end_close, '__wrapped__') else acc.year_end_close()


def test_year_end_close_posts_balanced_entry(close_env):
    _post_close(2025)
    header = [p for sql, p in close_env if 'journal_entries' in sql]
    lines = [p for sql, p in close_env if 'journal_lines' in sql]
    assert header[0][0] == '2025-12-31' and header[0][1] == 'YECLOSE-2025'
    total_dr = sum(Decimal(str(p[2])) for p in lines)
    total_cr = sum(Decimal(str(p[3])) for p in lines)
    assert total_dr == total_cr == Decimal('10500.00')
    re_line = [p for p in lines if p[1] == 30][0]
    assert (re_line[2], re_line[3]) == (Decimal('0.00'), Decimal('3000.00'))   # profit -> credit RE
    by_acct = {p[1]: (p[2], p[3]) for p in lines}
    assert by_acct[10] == (Decimal('10000.00'), Decimal('0.00'))   # income debited to zero
    assert by_acct[20] == (Decimal('0.00'), Decimal('6000.00'))    # expense credited to zero


def test_year_end_close_refuses_unfinished_year(close_env):
    _post_close(date.today().year)
    assert close_env == []


def test_year_end_close_refuses_when_earlier_year_open(close_env, monkeypatch):
    monkeypatch.setattr(acc, '_year_summaries', lambda: [
        {'yr': 2024, 'close_entry': None, 'net': Decimal('5.00'), 'year_ended': True}])
    _post_close(2025)
    assert close_env == []


def test_new_routes_registered():
    endpoints = {r.endpoint for r in appmod.app.url_map.iter_rules()}
    assert {'year_end_close', 'ledger_health'} <= endpoints
