"""Cookie sessions and strict Origin validation for browser mutations."""
import os
from functools import lru_cache
from fastapi import Depends, HTTPException, Request
from app.services.auth_service import AuthService

COOKIE_NAME = 'repomind_session'


def secure_cookies():
    # Secure by default; explicitly opt out only for loopback development.
    return os.getenv('AUTH_LOCAL_DEV', 'false').lower() != 'true'


def trusted_origins():
    origin = os.getenv('FRONTEND_ORIGIN', '').strip().rstrip('/')
    origins = {origin} if origin else set()
    if not secure_cookies():
        origins.update(f'http://{host}:{port}' for host in ('localhost', '127.0.0.1') for port in (3000, 5173, 8000))
    return origins


def require_trusted_origin(request: Request):
    # Reject absent/null origins too. Non-browser clients must supply Origin.
    if request.headers.get('origin') not in trusted_origins():
        raise HTTPException(403, 'Untrusted request origin.')


@lru_cache(maxsize=1)
def get_auth_service():
    return AuthService()


def require_user(request: Request, service: AuthService = Depends(get_auth_service)):
    user = service.get_session_user(request.cookies.get(COOKIE_NAME))
    if user is None:
        raise HTTPException(401, 'Authentication required.')
    return user
