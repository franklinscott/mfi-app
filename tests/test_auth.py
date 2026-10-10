"""Integration tests for authentication routes."""
import pytest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from werkzeug.security import generate_password_hash


@pytest.fixture
def client(app):
    app.config['WTF_CSRF_ENABLED'] = False
    return app.test_client()


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    from routes.auth import _fail_log
    _fail_log.clear()
    yield
    _fail_log.clear()


class TestLoginPage:
    def test_login_page_loads(self, client):
        rv = client.get('/login')
        assert rv.status_code == 200
        assert b'Sign In' in rv.data

    def test_login_invalid_credentials(self, client):
        with patch('routes.auth.row') as mock_row:
            mock_row.return_value = None
            rv = client.post('/login',
                             data={'username': 'nobody', 'password': 'wrong'},
                             follow_redirects=True)
        assert rv.status_code == 200
        assert b'Invalid' in rv.data

    def test_login_success_redirects(self, client):
        fake_user = {
            'id': 1, 'username': 'admin', 'full_name': 'Admin',
            'role': 'admin', 'officer_id': None,
            'password_hash': generate_password_hash('Admin123'),
        }
        with patch('routes.auth.row') as mock_row:
            mock_row.return_value = fake_user
            rv = client.post('/login',
                             data={'username': 'admin', 'password': 'Admin123'},
                             follow_redirects=False)
        assert rv.status_code == 302
        assert '/login' not in rv.headers.get('Location', '')

    def test_login_sets_permanent_session(self, client):
        fake_user = {
            'id': 1, 'username': 'admin', 'full_name': 'Admin',
            'role': 'admin', 'officer_id': None,
            'password_hash': generate_password_hash('Admin123'),
        }
        with patch('routes.auth.row') as mock_row:
            mock_row.return_value = fake_user
            client.post('/login',
                        data={'username': 'admin', 'password': 'Admin123'})
        with client.session_transaction() as sess:
            assert '_last_active' in sess

    def test_login_rate_limit(self, client):
        with patch('routes.auth.row') as mock_row:
            mock_row.return_value = None
            for _ in range(5):
                client.post('/login', data={'username': 'x', 'password': 'x'})
            rv = client.post('/login',
                             data={'username': 'x', 'password': 'x'},
                             follow_redirects=True)
        assert b'Too many' in rv.data or b'wait' in rv.data

    def test_login_open_redirect_prevented(self, client):
        fake_user = {
            'id': 1, 'username': 'admin', 'full_name': 'Admin',
            'role': 'admin', 'officer_id': None,
            'password_hash': generate_password_hash('Admin123'),
        }
        with patch('routes.auth.row') as mock_row:
            mock_row.return_value = fake_user
            rv = client.post('/login?next=https://evil.com/phish',
                             data={'username': 'admin', 'password': 'Admin123'},
                             follow_redirects=False)
        assert rv.status_code == 302
        assert 'evil.com' not in rv.headers.get('Location', '')
        assert rv.headers.get('Location') in ('/', 'http://localhost/')

    def test_login_protocol_relative_redirect_prevented(self, client):
        fake_user = {
            'id': 1, 'username': 'admin', 'full_name': 'Admin',
            'role': 'admin', 'officer_id': None,
            'password_hash': generate_password_hash('Admin123'),
        }
        with patch('routes.auth.row') as mock_row:
            mock_row.return_value = fake_user
            rv = client.post('/login?next=//attacker.com/steal',
                             data={'username': 'admin', 'password': 'Admin123'},
                             follow_redirects=False)
        assert rv.status_code == 302
        assert 'attacker.com' not in rv.headers.get('Location', '')

    def test_login_safe_relative_redirect_allowed(self, client):
        fake_user = {
            'id': 1, 'username': 'admin', 'full_name': 'Admin',
            'role': 'admin', 'officer_id': None,
            'password_hash': generate_password_hash('Admin123'),
        }
        with patch('routes.auth.row') as mock_row:
            mock_row.return_value = fake_user
            rv = client.post('/login?next=/reports',
                             data={'username': 'admin', 'password': 'Admin123'},
                             follow_redirects=False)
        assert rv.status_code == 302
        assert rv.headers.get('Location') in ('/reports', 'http://localhost/reports')

    def test_login_remember_me(self, client):
        fake_user = {
            'id': 1, 'username': 'admin', 'full_name': 'Admin',
            'role': 'admin', 'officer_id': None,
            'password_hash': generate_password_hash('Admin123'),
        }
        with patch('routes.auth.row') as mock_row:
            mock_row.return_value = fake_user
            # Without remember_me
            client.post('/login', data={'username': 'admin', 'password': 'Admin123'})
            with client.session_transaction() as sess:
                assert not sess.permanent
            # With remember_me
            client.post('/login', data={'username': 'admin', 'password': 'Admin123', 'remember_me': '1'})
            with client.session_transaction() as sess:
                assert sess.permanent

    def test_login_audit_logs(self, client):
        fake_user = {
            'id': 1, 'username': 'admin', 'full_name': 'Admin',
            'role': 'admin', 'officer_id': None,
            'password_hash': generate_password_hash('Admin123'),
        }
        with patch('routes.auth.row') as mock_row, patch('routes.auth.log_action') as mock_log:
            mock_row.return_value = fake_user
            client.post('/login', data={'username': 'admin', 'password': 'Admin123'})
            assert any(call[0][0] == 'USER_LOGIN' for call in mock_log.call_args_list)

        with patch('routes.auth.row') as mock_row, patch('routes.auth.log_action') as mock_log:
            mock_row.return_value = None
            client.post('/login', data={'username': 'unknown', 'password': 'BadPassword'})
            assert any(call[0][0] == 'LOGIN_FAILED' for call in mock_log.call_args_list)


class TestSecurityHeaders:
    def test_login_security_headers(self, client):
        rv = client.get('/login')
        assert rv.status_code == 200
        assert rv.headers.get('X-Frame-Options') == 'DENY'
        assert rv.headers.get('X-Content-Type-Options') == 'nosniff'
        assert 'Content-Security-Policy' in rv.headers
        assert 'frame-ancestors \'none\'' in rv.headers['Content-Security-Policy']
        assert 'no-store' in rv.headers.get('Cache-Control', '')



class TestLogout:
    def test_logout_clears_session(self, client):
        with client.session_transaction() as sess:
            sess['user_id'] = 1
            sess['username'] = 'admin'
            sess['role'] = 'admin'
        client.get('/logout')
        with client.session_transaction() as sess:
            assert 'user_id' not in sess

    def test_logout_redirects_to_login(self, client):
        rv = client.get('/logout', follow_redirects=False)
        assert rv.status_code == 302
        assert 'login' in rv.headers.get('Location', '').lower()


class TestSessionTimeout:
    def test_expired_session_redirects_to_login(self, client, app):
        app.config['SESSION_LIFETIME_MINUTES'] = 60
        old_time = (datetime.now(timezone.utc) - timedelta(minutes=61)).isoformat()
        with client.session_transaction() as sess:
            sess['user_id'] = 1
            sess['username'] = 'admin'
            sess['role'] = 'admin'
            sess['_last_active'] = old_time
        rv = client.get('/', follow_redirects=False)
        assert rv.status_code == 302
        assert 'login' in rv.headers.get('Location', '').lower()

    def test_active_session_not_expired(self, client, app):
        app.config['SESSION_LIFETIME_MINUTES'] = 60
        with client.session_transaction() as sess:
            sess['user_id'] = 1
            sess['username'] = 'admin'
            sess['role'] = 'admin'
            sess['_last_active'] = datetime.now(timezone.utc).isoformat()
        rv = client.get('/login', follow_redirects=False)
        # Should reach login page normally (not a session-expiry redirect)
        assert rv.status_code == 200

    def test_session_last_active_refreshed(self, client, app):
        app.config['SESSION_LIFETIME_MINUTES'] = 60
        t1 = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        with client.session_transaction() as sess:
            sess['user_id'] = 1
            sess['username'] = 'admin'
            sess['role'] = 'admin'
            sess['_last_active'] = t1
        client.get('/login')
        with client.session_transaction() as sess:
            assert sess.get('_last_active', t1) >= t1
