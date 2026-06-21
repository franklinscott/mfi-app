"""
Pytest configuration and fixtures for MFI application tests.
"""
import pytest
import sys
from pathlib import Path

# Add parent directory to path to import app modules
sys.path.insert(0, str(Path(__file__).parent.parent))

from app import app as flask_app
from config import TestingConfig


@pytest.fixture
def app():
    """Create application for testing."""
    flask_app.config.from_object(TestingConfig())
    return flask_app


@pytest.fixture
def client(app):
    """Create test client."""
    return app.test_client()


@pytest.fixture
def runner(app):
    """Create CLI runner for testing commands."""
    return app.test_cli_runner()


@pytest.fixture
def auth_user_data():
    """Fixture for test user data."""
    return {
        'username': 'testuser',
        'password': 'testpass123',
        'full_name': 'Test User'
    }


class AuthActions:
    """Helper class for authentication actions in tests."""
    
    def __init__(self, client):
        self.client = client

    def login(self, username='admin', password='admin123'):
        """Log in user."""
        return self.client.post(
            '/login',
            data={'username': username, 'password': password},
            follow_redirects=True
        )

    def logout(self):
        """Log out user."""
        return self.client.get('/logout', follow_redirects=True)


@pytest.fixture
def auth(client):
    """Authentication helper fixture."""
    return AuthActions(client)
