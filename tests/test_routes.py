"""Integration tests for route access control and input validation."""
import pytest
from unittest.mock import patch


@pytest.fixture
def client(app):
    app.config['WTF_CSRF_ENABLED'] = False
    return app.test_client()


def _login_session(client, role='admin'):
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = role
        sess['role'] = role
        from datetime import datetime, timezone
        sess['_last_active'] = datetime.now(timezone.utc).isoformat()


class TestAccessControl:
    def test_dashboard_requires_login(self, client):
        rv = client.get('/', follow_redirects=False)
        assert rv.status_code == 302
        assert 'login' in rv.headers.get('Location', '').lower()

    def test_admin_route_requires_login(self, client):
        rv = client.get('/admin/users', follow_redirects=False)
        assert rv.status_code == 302
        assert 'login' in rv.headers.get('Location', '').lower()

    def test_admin_route_rejects_non_admin(self, client):
        _login_session(client, role='staff')
        rv = client.get('/admin/users')
        assert rv.status_code == 403

    def test_admin_route_rejects_officer(self, client):
        _login_session(client, role='officer')
        rv = client.get('/admin/users')
        assert rv.status_code == 403

    def test_admin_route_allows_admin(self, client):
        _login_session(client, role='admin')
        with patch('routes.admin.rows') as mock_rows:
            mock_rows.return_value = []
            rv = client.get('/admin/users')
        assert rv.status_code == 200


class TestPasswordStrength:
    def test_create_user_rejects_short_password(self, client):
        _login_session(client, role='admin')
        with patch('routes.admin.rows') as mock_rows:
            mock_rows.return_value = []
            rv = client.post('/admin/users/new', data={
                'username': 'newuser', 'password': 'short',
                'full_name': 'New User', 'role': 'staff',
            }, follow_redirects=True)
        assert rv.status_code == 200
        assert b'8 characters' in rv.data

    def test_create_user_rejects_no_uppercase(self, client):
        _login_session(client, role='admin')
        with patch('routes.admin.rows') as mock_rows:
            mock_rows.return_value = []
            rv = client.post('/admin/users/new', data={
                'username': 'newuser', 'password': 'alllower1',
                'full_name': 'New User', 'role': 'staff',
            }, follow_redirects=True)
        assert rv.status_code == 200
        assert b'uppercase' in rv.data

    def test_create_user_rejects_no_digit(self, client):
        _login_session(client, role='admin')
        with patch('routes.admin.rows') as mock_rows:
            mock_rows.return_value = []
            rv = client.post('/admin/users/new', data={
                'username': 'newuser', 'password': 'NoDigitHere',
                'full_name': 'New User', 'role': 'staff',
            }, follow_redirects=True)
        assert rv.status_code == 200
        assert b'digit' in rv.data

    def test_create_user_accepts_strong_password(self, client):
        _login_session(client, role='admin')
        with patch('routes.admin.rows') as mock_rows, \
             patch('routes.admin.insert') as mock_insert:
            mock_rows.return_value = []
            mock_insert.return_value = 99
            rv = client.post('/admin/users/new', data={
                'username': 'newuser', 'password': 'StrongPass1',
                'full_name': 'New User', 'role': 'staff',
            }, follow_redirects=False)
        assert rv.status_code == 302
        mock_insert.assert_called_once()


class TestAdminPasswordRecovery:
    def test_reset_password_requires_admin(self, client):
        _login_session(client, role='staff')
        rv = client.post('/admin/users/2/reset-password')
        assert rv.status_code == 403

    def test_reset_password_sets_force_change(self, client):
        _login_session(client, role='admin')
        user = {
            'id': 2, 'username': 'officer1', 'full_name': 'Field Officer',
            'is_active': True,
        }
        with patch('routes.admin.row', return_value=user), \
             patch('routes.admin.execute') as mock_execute, \
             patch('routes.admin.log_action') as mock_log, \
             patch('routes.admin._temporary_password', return_value='Tmp-TestPassword-A1'):
            rv = client.post('/admin/users/2/reset-password')

        assert rv.status_code == 200
        assert b'Tmp-TestPassword-A1' in rv.data
        assert b'change' in rv.data.lower()
        assert 'force_password_change=1' in mock_execute.call_args.args[0]
        mock_log.assert_called_once()


class TestPasswordValidator:
    """Unit tests for the validate_password_strength function."""

    def test_rejects_too_short(self):
        from validators import validate_password_strength, ValidationError
        with pytest.raises(ValidationError, match='8 characters'):
            validate_password_strength('Ab1')

    def test_rejects_no_uppercase(self):
        from validators import validate_password_strength, ValidationError
        with pytest.raises(ValidationError, match='uppercase'):
            validate_password_strength('alllower1')

    def test_rejects_no_digit(self):
        from validators import validate_password_strength, ValidationError
        with pytest.raises(ValidationError, match='digit'):
            validate_password_strength('NoDigitsHere')

    def test_accepts_valid_password(self):
        from validators import validate_password_strength
        assert validate_password_strength('StrongPass1') == 'StrongPass1'

    def test_rejects_empty(self):
        from validators import validate_password_strength, ValidationError
        with pytest.raises(ValidationError):
            validate_password_strength('')


class TestJournalEntries:
    def test_journal_list_loads_successfully(self, client):
        _login_session(client, role='accountant')
        rv = client.get('/accounts/journal/list')
        assert rv.status_code == 200
        assert b'Journal Entries' in rv.data

    def test_journal_form_loads_successfully(self, client):
        _login_session(client, role='accountant')
        rv = client.get('/accounts/journal')
        assert rv.status_code == 200
        assert b'New Journal Entry' in rv.data
        assert b'csrf_token' in rv.data

    def test_journal_entry_unbalanced_rejected(self, client):
        _login_session(client, role='accountant')
        with patch('routes.accounts.rows') as mock_rows:
            mock_rows.return_value = [{'id': 1, 'code': '1000', 'name': 'Cash'}]
            rv = client.post('/accounts/journal', data={
                'entry_date': '2026-09-19',
                'account_id': ['1', '1'],
                'debit': ['100', '0'],
                'credit': ['0', '50'],
            }, follow_redirects=True)
            assert b'not balanced' in rv.data

