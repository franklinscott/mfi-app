"""Import all route modules to register endpoints with Flask."""
from . import auth
from . import working_day
from . import members
from . import loans
from . import savings
from . import reports
from . import accounts
from . import admin
from . import import_data
from . import entities
from . import controls

__all__ = [
    'auth',
    'working_day',
    'members',
    'loans',
    'savings',
    'reports',
    'accounts',
    'admin',
    'import_data',
    'entities',
    'controls',
]
