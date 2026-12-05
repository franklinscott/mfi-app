"""Regression tests for the 2026-12 security/reliability hardening batch."""
from datetime import datetime, timezone

import pytest

import app as app_module
from config import is_loopback_host, validate_config
from routes.controls import is_allowed_document
from routes.members import _image_extension


@pytest.fixture
def client(app):
    app.config['WTF_CSRF_ENABLED'] = False
    return app.test_client()


def _login(client, role='admin'):
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = role
        sess['role'] = role
        sess['_last_active'] = datetime.now(timezone.utc).isoformat()


def test_healthz_does_not_leak_database_name(client, monkeypatch):
    monkeypatch.setattr(app_module, 'scalar', lambda *a, **k: 'MFI_SECRET_DB')
    rv = client.get('/healthz')
    assert rv.status_code == 200
    assert rv.get_json()['database'] == 'ok'
    assert b'MFI_SECRET_DB' not in rv.data


def test_direct_static_kyc_access_is_blocked(client):
    _login(client)
    assert client.get('/static/member_documents/1/passport.pdf').status_code == 404
    assert client.get('/static/member_photos/member_1.jpg').status_code == 404


def test_member_photo_route_requires_login(client):
    rv = client.get('/member-photo/member_1.jpg')
    assert rv.status_code == 302
    assert 'login' in rv.headers['Location'].lower()


def test_member_file_rejects_traversal(client):
    _login(client)
    assert client.get('/member-file/etc/passwd').status_code == 404
    assert client.get('/member-file/member_documents/1/..').status_code == 404


def test_login_db_error_is_not_leaked(client):
    from routes import auth
    auth._fail_log.clear()

    def boom(*a, **k):
        raise RuntimeError('secret SQL detail: login sa, password hunter2')

    original = auth.row
    auth.row = boom
    try:
        rv = client.post('/login', data={'username': 'admin', 'password': 'x'})
    finally:
        auth.row = original
        auth._fail_log.clear()

    assert rv.status_code == 503
    assert b'secret SQL detail' not in rv.data
    assert b'temporarily unavailable' in rv.data.lower()


def test_document_extension_allowlist():
    assert is_allowed_document('passport.PDF')
    assert is_allowed_document('scan.jpeg')
    assert not is_allowed_document('payload.html')
    assert not is_allowed_document('payload.svg')
    assert not is_allowed_document('noextension')


def test_image_signature_validation():
    assert _image_extension(b'\xff\xd8\xff\xe0\x00\x10JFIF') == 'jpg'
    assert _image_extension(b'\x89PNG\r\n\x1a\n\x00\x00') == 'png'
    assert _image_extension(b'<html><script>alert(1)</script>') is None


def test_loopback_detection():
    assert is_loopback_host('127.0.0.1')
    assert is_loopback_host('localhost')
    assert is_loopback_host('::1')
    assert not is_loopback_host('0.0.0.0')
    assert not is_loopback_host('192.168.1.10')


def test_production_refuses_default_secret():
    class Cfg:
        FLASK_ENV = 'production'
        FLASK_SECRET_KEY = 'dev-secret-key-change-in-production'

    with pytest.raises(RuntimeError):
        validate_config(Cfg())

    class Good:
        FLASK_ENV = 'production'
        FLASK_SECRET_KEY = 'a-long-random-production-secret-value-123456'

    assert validate_config(Good()).FLASK_SECRET_KEY.startswith('a-long')
