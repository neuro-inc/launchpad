import hashlib
import logging
import re
from datetime import UTC, datetime
from typing import Any, Mapping
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import RedirectResponse, Response

from launchpad.apps.models import InstalledApp
from launchpad.apps.service import AppService, DepAppService
from launchpad.auth import AUTH_REDIRECT_HEADERS, HEADER_X_FORWARDED_URI
from launchpad.auth.dependencies import (
    authorize_app_email,
    resolve_app_for_authorization,
    token_from_string,
)
from launchpad.auth.login_monitor import login_failed
from launchpad.auth.models import AliasSession
from launchpad.auth.oauth import DepOauth, Oauth
from launchpad.auth.static_hostname import (
    LOGIN_TTL_SECONDS,
    DepStaticHostnameAuth,
    StaticHostnameAuthService,
)
from launchpad.errors import Forbidden


logger = logging.getLogger(__name__)
static_hostname_router = APIRouter()


def _attempt_id(login: str) -> str:
    return hashlib.sha256(login.encode()).hexdigest()[:32]


def _redirect_with_static_hostname_session(
    app_url: str,
    session: str,
    static_hostname_auth: StaticHostnameAuthService,
    nonce_cookie: str,
) -> RedirectResponse:
    response = RedirectResponse(f"{app_url}/", headers=AUTH_REDIRECT_HEADERS)
    response.set_cookie(
        static_hostname_auth.session_cookie,
        session,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/",
    )
    response.delete_cookie(
        nonce_cookie,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


async def begin_static_hostname_login(
    hostname: str,
    app_id: UUID,
    oauth: Oauth,
    static_hostname_auth: StaticHostnameAuthService,
) -> RedirectResponse:
    login, nonce = await static_hostname_auth.begin(hostname, app_id)
    response = RedirectResponse(
        f"{oauth.auth_base_url}/static-hostname/start?{urlencode({'login': login})}",
        headers=AUTH_REDIRECT_HEADERS,
    )
    response.set_cookie(
        f"{static_hostname_auth.nonce_cookie}-{_attempt_id(login)}",
        nonce,
        max_age=LOGIN_TTL_SECONDS,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


async def handle_static_hostname_handoff(
    request: Request,
    app_id: UUID,
    static_hostname_auth: StaticHostnameAuthService,
    *,
    hostname: str,
    is_cross_domain: bool,
) -> RedirectResponse | None:
    if not is_cross_domain:
        return None
    forwarded_uri = urlsplit(request.headers.get(HEADER_X_FORWARDED_URI, ""))
    if forwarded_uri.path != static_hostname_auth.callback_path:
        return None
    params = parse_qs(forwarded_uri.query, keep_blank_values=True)
    grants = params.get("grant", [])
    attempts = params.get("attempt", [])
    if len(grants) != 1 or not grants[0]:
        login_failed("handoff", "invalid_grant")
        raise Forbidden()
    if len(attempts) != 1 or not re.fullmatch("[0-9a-f]{32}", attempts[0]):
        login_failed("handoff", "invalid_attempt")
        raise Forbidden()
    nonce_cookie = f"{static_hostname_auth.nonce_cookie}-{attempts[0]}"
    nonce = request.cookies.get(nonce_cookie)
    if not nonce:
        login_failed("handoff", "missing_nonce")
        raise Forbidden()
    try:
        session = await static_hostname_auth.redeem(
            grants[0],
            nonce,
            hostname,
            app_id,
            current_session=request.cookies.get(static_hostname_auth.session_cookie),
        )
    except Forbidden:
        login_failed("handoff", "redemption_denied")
        raise
    logger.info("login_succeeded stage=handoff")
    return _redirect_with_static_hostname_session(
        f"https://{hostname}", session, static_hostname_auth, nonce_cookie
    )


async def _resolve_pending_login_app(
    app_service: AppService, pending_login: AliasSession
) -> InstalledApp:
    installed_app = await resolve_app_for_authorization(
        app_service, pending_login.hostname
    )
    if installed_app is None or installed_app.app_id != pending_login.app_id:
        raise Forbidden()
    return installed_app


def _token_expires_at(token: Mapping[str, Any]) -> datetime:
    expiry = token.get("exp")
    if not isinstance(expiry, (int, float)) or isinstance(expiry, bool):
        raise Forbidden()
    try:
        expires_at = datetime.fromtimestamp(expiry, UTC)
    except (ValueError, OverflowError, OSError):
        raise Forbidden() from None
    if expires_at <= datetime.now(UTC):
        raise Forbidden()
    return expires_at


async def validate_static_login(
    login: str,
    app_service: AppService,
    static_hostname_auth: StaticHostnameAuthService,
) -> None:
    pending_login = await static_hostname_auth.read_login(login)
    await _resolve_pending_login_app(app_service, pending_login)


@static_hostname_router.get("/static-hostname/start")
async def start_static_hostname_login(
    login: str,
    app_service: DepAppService,
    static_hostname_auth: DepStaticHostnameAuth,
    oauth: DepOauth,
) -> Response:
    try:
        await validate_static_login(login, app_service, static_hostname_auth)
    except HTTPException as error:
        login_failed("start", "login_denied", status=error.status_code)
        raise
    return oauth.redirect_static(login)


async def finish_static_hostname_login(
    request: Request,
    login: str,
    app_service: AppService,
    static_hostname_auth: StaticHostnameAuthService,
    token: str,
) -> RedirectResponse:
    # Use this exchange's token before another callback can replace the session cookie.
    pending_login = await static_hostname_auth.read_login(login)
    installed_app = await _resolve_pending_login_app(app_service, pending_login)
    decoded = await token_from_string(
        request.app.http, request.app.config.keycloak, token
    )
    email = authorize_app_email(installed_app, decoded)
    expires_at = _token_expires_at(decoded)
    grant = await static_hostname_auth.issue(login, token, expires_at, email)
    query = urlencode({"grant": grant, "attempt": _attempt_id(login)})
    response = RedirectResponse(
        f"https://{pending_login.hostname}{static_hostname_auth.callback_path}?{query}",
        headers=AUTH_REDIRECT_HEADERS,
    )
    # Logout must revoke this browser's grant even if another callback replaces the cluster token.
    response.set_cookie(
        static_hostname_auth.logout_cookie_prefix + _attempt_id(login),
        login,
        expires=expires_at,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response
