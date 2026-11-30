"""Authentication routes. Repository authorization is a separate integration step."""
import logging
import hashlib
from app.services.rate_limit_service import rate_limiter, LOGIN_IP, LOGIN_ACCOUNT, REGISTER_IP
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse
from app.services.auth_service import AuthService, DuplicateEmailError
from app.security.auth_dependencies import (
    COOKIE_NAME, get_auth_service, require_trusted_origin, require_user, secure_cookies,
)

class AuthRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def sanitized(request):
            try:
                response = await handler(request)
            except RequestValidationError:
                response = JSONResponse(status_code=422, content={'detail': 'Invalid authentication request.'})
            except HTTPException as error:
                response = JSONResponse(status_code=error.status_code, content={'detail': error.detail}, headers=error.headers)
            except Exception:
                logger.error('Authentication request failed.')
                response = JSONResponse(status_code=503, content={'detail': 'Authentication unavailable.'})
            response.headers['Cache-Control'] = 'no-store'
            return response
        return sanitized


router = APIRouter(prefix='/auth', tags=['Authentication'], route_class=AuthRoute)
logger = logging.getLogger(__name__)


class Credentials(BaseModel):
    email: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=12, max_length=128)


class PublicUser(BaseModel):
    user_id: str
    email: str
    created_at: int


def client_identity(request: Request) -> str:
    # Trust only the ASGI peer identity; configure trusted proxies at the server.
    return request.client.host if request.client and request.client.host else "unknown"


def no_cache(response: Response):
    response.headers['Cache-Control'] = 'no-store'


@router.post('/register', status_code=201, response_model=PublicUser,
             dependencies=[Depends(require_trusted_origin)])
def register(body: Credentials, response: Response, request: Request, service: AuthService = Depends(get_auth_service)):
    no_cache(response)
    rate_limiter.check("register-ip", client_identity(request), REGISTER_IP)
    try:
        return service.register(body.email, body.password.get_secret_value())
    except DuplicateEmailError:
        raise HTTPException(409, 'Unable to register this email.') from None
    except ValueError:
        raise HTTPException(400, 'Invalid registration details.') from None
    except Exception:
        logger.error('Registration failed.')
        raise HTTPException(500, 'Registration unavailable.') from None


@router.post('/login', response_model=PublicUser, dependencies=[Depends(require_trusted_origin)])
def login(body: Credentials, request: Request, response: Response,
          service: AuthService = Depends(get_auth_service)):
    no_cache(response)
    rate_limiter.check("login-ip", client_identity(request), LOGIN_IP)
    account = hashlib.sha256(body.email.strip().lower().encode("utf-8", errors="surrogatepass")).hexdigest()
    rate_limiter.check("login-account", account, LOGIN_ACCOUNT)
    try:
        user = service.authenticate(body.email, body.password.get_secret_value())
        if user is None:
            raise HTTPException(401, 'Invalid email or password.')
        service.revoke_session(request.cookies.get(COOKIE_NAME))
        session = service.create_session(user['user_id'])
        response.set_cookie(COOKIE_NAME, session['token'], max_age=service.SESSION_SECONDS,
                            httponly=True, secure=secure_cookies(), samesite='strict', path='/')
        return user
    except HTTPException:
        raise
    except Exception:
        logger.error('Login failed.')
        raise HTTPException(503, 'Login unavailable.') from None


@router.post('/logout', dependencies=[Depends(require_trusted_origin)])
def logout(request: Request, response: Response, service: AuthService = Depends(get_auth_service)):
    no_cache(response)
    service.revoke_session(request.cookies.get(COOKIE_NAME))
    response.delete_cookie(COOKIE_NAME, path='/', secure=secure_cookies(), httponly=True, samesite='strict')
    return {'message': 'Logged out.'}


@router.get('/me', response_model=PublicUser)
def me(response: Response, user: dict = Depends(require_user)):
    no_cache(response)
    return user
