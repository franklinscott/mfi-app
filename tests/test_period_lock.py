"""Accounting period lock: fails closed and is enforced inside _auto_post.
The database triggers are covered by the migration; these tests need no SQL Server."""
import pytest

import app as A
import db


def _boom(*a, **k):
    raise db.DatabaseError('database unavailable')


def test_lock_check_fails_closed(monkeypatch):
    monkeypatch.setattr(A, 'row', _boom)
    assert A.period_lock_state('2026-01-05') is None
    assert A.is_accounting_period_locked('2026-01-05') is True
    with pytest.raises(A.PeriodLockedError, match='could not be verified'):
        A.assert_period_open('2026-01-05')


def test_lock_state_open_and_locked(monkeypatch):
    monkeypatch.setattr(A, 'row', lambda sql, p=(): None)
    assert A.period_lock_state('2026-01-05') is False
    A.assert_period_open('2026-01-05')          # no exception
    monkeypatch.setattr(A, 'row', lambda sql, p=(): {'id': 1})
    assert A.period_lock_state('2026-01-05') is True
    with pytest.raises(A.PeriodLockedError, match='locked accounting period'):
        A.assert_period_open('2026-01-05')


def test_auto_post_refuses_locked_date_and_fails_request(app, monkeypatch):
    inserted = []
    monkeypatch.setattr(A, 'row', lambda sql, p=(): {'id': 1})   # every lookup "finds" a lock
    monkeypatch.setattr(A, 'insert', lambda *a, **k: inserted.append(a) or 1)
    with app.test_request_context():
        db.begin_unit_of_work()
        with pytest.raises(A.PeriodLockedError):
            A._auto_post('1001', '2001', 100, '2026-01-05', 'SAV1-T1', 'Deposit')
        assert inserted == []
        assert db.unit_of_work_failed()
        db.end_unit_of_work(commit=False)


def test_auto_post_refuses_when_lock_unverifiable(app, monkeypatch):
    inserted = []
    monkeypatch.setattr(A, 'row', _boom)
    monkeypatch.setattr(A, 'insert', lambda *a, **k: inserted.append(a) or 1)
    with app.test_request_context():
        with pytest.raises(A.PeriodLockedError, match='could not be verified'):
            A._auto_post('1001', '2001', 100, '2026-01-05', 'SAV1-T1', 'Deposit')
    assert inserted == []
