"""Officer portfolio scope: an officer can only reach records in their own groups."""
import sys
import types

import pytest

if 'pyodbc' not in sys.modules:
    try:
        import pyodbc  # noqa: F401
    except ImportError:
        fake = types.ModuleType('pyodbc')
        fake.DatabaseError = type('DatabaseError', (Exception,), {})
        fake.Error = Exception
        def _no_db(*a, **k):
            raise fake.DatabaseError('no database in unit tests')
        fake.connect = _no_db
        sys.modules['pyodbc'] = fake

import app as A  # noqa: E402

GROUPS = {1: 7, 2: 8}                  # group -> officer
MEMBERS = {10: 1, 20: 2, 30: None}     # member -> group (30 = individual client)
LOANS = {100: 10, 200: 20, 300: 30}    # loan -> member
SAVINGS = {1000: 10, 2000: 20}         # savings account -> member


def _fake_row(sql, params=()):
    key = params[0]
    if 'FROM groups g WHERE g.id=?' in sql:
        return {'officer_id': GROUPS[key], 'group_id': key} if key in GROUPS else None
    if 'FROM members m LEFT JOIN groups g' in sql:
        if key not in MEMBERS:
            return None
        g = MEMBERS[key]
        return {'officer_id': GROUPS.get(g), 'group_id': g}
    if 'FROM loan_accounts la' in sql:
        m = LOANS.get(key)
        return None if m is None else {'officer_id': GROUPS.get(MEMBERS[m]), 'group_id': MEMBERS[m]}
    if 'FROM savings_accounts sa' in sql:
        m = SAVINGS.get(key)
        return None if m is None else {'officer_id': GROUPS.get(MEMBERS[m]), 'group_id': MEMBERS[m]}
    return None


@pytest.fixture
def as_user(monkeypatch):
    monkeypatch.setattr(A, 'row', _fake_row)

    def _ctx(role, officer_id=None):
        ctx = A.app.test_request_context('/')
        ctx.push()
        from flask import session
        session['role'] = role
        if officer_id is not None:
            session['officer_id'] = officer_id
        return ctx
    return _ctx


@pytest.mark.parametrize('role,officer,kind,obj,expected', [
    ('admin', None, 'loan', 200, True),
    ('manager', None, 'member', 20, True),
    ('cashier', None, 'loan', 200, True),     # not linked to an officer: unchanged
    ('officer', 7, 'loan', 100, True),
    ('officer', 7, 'loan', 200, False),       # another officer's loan
    ('officer', 7, 'member', 20, False),
    ('officer', 7, 'group', 2, False),
    ('officer', 7, 'group', 1, True),
    ('officer', 7, 'savings', 2000, False),
    ('officer', 7, 'savings', 1000, True),
    ('officer', 7, 'loan', 300, True),        # unassigned individual client
    ('officer', None, 'loan', 100, False),    # officer user not linked to anyone
    ('officer', 7, 'loan', 'abc', False),
])
def test_can_access(as_user, role, officer, kind, obj, expected):
    ctx = as_user(role, officer)
    try:
        assert A.can_access(kind, obj) is expected
    finally:
        ctx.pop()


def test_unlinked_officer_lists_show_nothing(as_user):
    ctx = as_user('officer')
    try:
        assert A.my_officer_id() == -1
    finally:
        ctx.pop()


@pytest.mark.parametrize('endpoint', [
    'loan_detail', 'loan_print_schedule', 'loan_repay', 'individual_transaction', 'collection',
    'group_view', 'group_qualify', 'member_new', 'member_view', 'member_statement',
    'member_edit', 'member_move', 'member_photo', 'savings_detail', 'savings_transact',
])
def test_routes_are_scoped(endpoint):
    fn = A.app.view_functions[endpoint]
    found = False
    while hasattr(fn, '__wrapped__'):
        if {'kind', 'arg'} <= set(fn.__code__.co_freevars):
            found = True
        fn = fn.__wrapped__
    assert found, f'{endpoint} has no @scoped check'
