import base64
import hashlib
import uuid
from http.cookies import SimpleCookie
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientResponseError, ClientSession
from starlette.requests import Request
from starlette.responses import RedirectResponse
from yarl import URL

from launchpad.auth.api import get_callback
from launchpad.auth.dependencies import auth_required
from launchpad.auth.models import User
from launchpad.auth.oauth import Oauth, OauthError, StaticLogin
from launchpad.config import KeycloakConfig
from launchpad.errors import Forbidden, Unauthorized


@pytest.fixture
def mock_request() -> MagicMock:
    request = MagicMock(spec=Request)
    request.headers = {}
    request.query_params = {}
    request.cookies = {}
    request.state = MagicMock()
    request.app = MagicMock()
    return request


@pytest.fixture
def mock_keycloak_config() -> KeycloakConfig:
    return KeycloakConfig(
        url=URL("http://mock-keycloak.com"),
        realm="mock-realm",
        client_id="mock-client-id",
    )


@pytest.fixture
def mock_http_session() -> AsyncMock:
    return AsyncMock(spec=ClientSession)


_TEST_APP_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


@pytest.fixture
def oauth_instance(
    mock_keycloak_config: KeycloakConfig, mock_http_session: AsyncMock
) -> Oauth:
    return Oauth(
        http=mock_http_session,
        keycloak_config=mock_keycloak_config,
        cookie_domain="mock-cookie.com",
        launchpad_domain="mock-launchpad.com",
        launchpad_app_id=_TEST_APP_ID,
    )


async def test_auth_required_success(mock_request: MagicMock) -> None:
    mock_request.headers["Authorization"] = "Bearer valid-token"
    # Patch _token_from_request to return a decoded token
    with patch(
        "launchpad.auth.dependencies._token_from_request", new=AsyncMock()
    ) as mock_token_from_request:
        mock_token_from_request.return_value = {
            "email": "test-user-id",
            "name": "testuser",
        }

        user = await auth_required(request=mock_request)

        assert isinstance(user, User)
        assert user.id == "test-user-id"
        assert user.email == "test-user-id"
        assert user.name == "testuser"
        mock_token_from_request.assert_called_once_with(
            mock_request
        )  # Corrected assertion


async def test_auth_required_no_authorization_header(mock_request: MagicMock) -> None:
    with pytest.raises(Unauthorized, match="Unathorized"):
        await auth_required(request=mock_request)

    # Ensure _token_from_request is not called
    with patch(
        "launchpad.auth.dependencies._token_from_request", new=AsyncMock()
    ) as mock_token_from_request:
        mock_token_from_request.assert_not_called()


async def test_auth_required_invalid_authorization_header(
    mock_request: MagicMock,
) -> None:
    mock_request.headers["Authorization"] = "InvalidToken"

    with pytest.raises(Unauthorized, match="Unathorized"):
        await auth_required(request=mock_request)

    # Ensure _token_from_request is not called
    with patch(
        "launchpad.auth.dependencies._token_from_request", new=AsyncMock()
    ) as mock_token_from_request:
        mock_token_from_request.assert_not_called()


async def test_auth_required_invalid_token(mock_request: MagicMock) -> None:
    mock_request.headers["Authorization"] = "Bearer invalid-token"
    # Patch _token_from_request to raise an exception
    with patch(
        "launchpad.auth.dependencies._token_from_request", new=AsyncMock()
    ) as mock_token_from_request:
        mock_token_from_request.side_effect = Unauthorized("Token decoding failed")

        with pytest.raises(Unauthorized, match="Token decoding failed"):
            await auth_required(request=mock_request)

        mock_token_from_request.assert_called_once_with(mock_request)


async def test_oauth_redirect(oauth_instance: Oauth, mock_request: MagicMock) -> None:
    original_redirect_uri = "https://original.com/path"
    response = oauth_instance.redirect(original_redirect_uri)

    assert isinstance(response, RedirectResponse)
    assert response.status_code == 307  # Temporary Redirect

    # Verify URL parameters
    redirect_url = URL(response.headers["location"])
    assert redirect_url.host == "mock-keycloak.com"
    assert redirect_url.path == "/realms/mock-realm/protocol/openid-connect/auth"
    assert redirect_url.query["client_id"] == "mock-client-id"
    assert redirect_url.query["response_type"] == "code"
    assert redirect_url.query["scope"] == "openid profile email offline_access"
    assert (
        redirect_url.query["redirect_uri"] == "https://mock-launchpad.com/auth/callback"
    )
    assert redirect_url.query["code_challenge_method"] == "S256"
    assert "code_challenge" in redirect_url.query
    assert "state" in redirect_url.query

    # Verify cookie
    cookie = response.headers["set-cookie"]
    assert oauth_instance._cookie_code_verifier in cookie
    assert "Max-Age=1800" in cookie and "Path=/auth" in cookie
    assert "Secure" in cookie and "HttpOnly" in cookie


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
async def test_overlapping_signins(
    oauth_instance: Oauth, mock_request: MagicMock, order: tuple[int, int]
) -> None:
    target = "https://app.mock-cookie.com"
    starts = [oauth_instance.redirect(target) for _ in range(2)]
    queries = [URL(start.headers["location"]).query for start in starts]
    cookies = SimpleCookie()
    for start in starts:
        cookies.load(start.headers["set-cookie"])
    assert len(cookies) == 2
    assert queries[0]["state"] != queries[1]["state"]
    for index in order:
        query = queries[index]
        mock_request.cookies = {key: value.value for key, value in cookies.items()}
        mock_request.query_params = {"code": "test-code", "state": query["state"]}
        with patch.object(
            oauth_instance, "_fetch_token", new=AsyncMock(return_value="token")
        ) as fetch:
            response = await get_callback(
                mock_request, oauth_instance, MagicMock(), MagicMock()
            )
        assert fetch.await_args is not None
        verifier = fetch.await_args.args[0]["code_verifier"]
        digest = hashlib.sha256(verifier.encode()).digest()
        assert (
            base64.urlsafe_b64encode(digest).decode().rstrip("=")
            == query["code_challenge"]
        )
        assert response.headers["location"] == target
        for header in response.headers.getlist("set-cookie"):
            if "Max-Age=0" in header:
                del cookies[header.split("=", 1)[0]]
    assert not cookies


@pytest.mark.parametrize(
    "params,reason",
    [
        ({"code": "private-code"}, "missing_state"),
        ({"state": "private-state"}, "missing_code"),
        ({"state": "private-state", "code": "private-code"}, "missing_verifier"),
        ({"error": "private-provider-message"}, "provider_error"),
    ],
)
async def test_oauth_callback_failure(
    oauth_instance: Oauth,
    mock_request: MagicMock,
    params: dict[str, str],
    reason: str,
    caplog: pytest.LogCaptureFixture,
    mock_http_session: AsyncMock,
) -> None:
    mock_request.method = "GET"
    mock_request.query_params = params
    mock_request.cookies = {"unrelated": "private-cookie"}
    response = await get_callback(
        mock_request, oauth_instance, MagicMock(), MagicMock()
    )
    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert b"Sign-in failed" in bytes(response.body)
    assert f"login_failed stage=callback reason={reason}" in caplog.text
    assert "private-" not in caplog.text
    assert b"private-" not in bytes(response.body)
    mock_http_session.post.assert_not_called()


async def test_static_retry_never_exchanges_a_code_without_its_verifier(
    oauth_instance: Oauth,
    mock_request: MagicMock,
    mock_http_session: AsyncMock,
) -> None:
    start = oauth_instance.redirect_static("x" * 43)
    mock_request.query_params = {
        "code": "discard",
        "state": URL(start.headers["location"]).query["state"],
    }
    with patch("launchpad.auth.api.validate_static_login", new=AsyncMock()) as validate:
        retry = await get_callback(
            mock_request, oauth_instance, MagicMock(), MagicMock()
        )
        assert retry.status_code == 307
        mock_request.query_params["state"] = URL(retry.headers["location"]).query[
            "state"
        ]
        failed = await get_callback(
            mock_request, oauth_instance, MagicMock(), MagicMock()
        )
        assert failed.status_code == 403
        assert "location" not in failed.headers
        validate.assert_awaited_once()
    mock_http_session.post.assert_not_called()


async def test_browser_token_rejection(
    oauth_instance: Oauth,
    mock_request: MagicMock,
    mock_http_session: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    start = oauth_instance.redirect("https://app.mock-cookie.com")
    state = URL(start.headers["location"]).query["state"]
    cookies = SimpleCookie(start.headers["set-cookie"])
    mock_request.method = "GET"
    mock_request.app.config.apolo.web_app_domain = "launchpad.mock-cookie.com"
    mock_request.headers = {"accept": "text/html"}
    mock_request.cookies = {key: value.value for key, value in cookies.items()}
    mock_request.query_params = {"state": state, "code": "private-code"}
    upstream = MagicMock()
    upstream.raise_for_status.side_effect = ClientResponseError(
        request_info=MagicMock(), history=(), status=400, message="private-message"
    )
    mock_http_session.post.return_value.__aenter__.return_value = upstream
    response = await get_callback(
        mock_request, oauth_instance, MagicMock(), MagicMock()
    )
    assert response.status_code == 403
    assert b"https://launchpad.mock-cookie.com/" in bytes(response.body)
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert "reason=token_rejected upstream_status=400" in caplog.text
    for secret in [state, "private-", *mock_request.cookies.values()]:
        assert secret not in caplog.text
        assert secret.encode() not in bytes(response.body)


async def test_expired_login_does_not_set_token(
    mock_request: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    oauth = MagicMock(spec=Oauth)
    oauth.callback.return_value = (StaticLogin("private-login"), "private-token")
    service = MagicMock()
    service.read_login = AsyncMock(side_effect=Forbidden())
    response = await get_callback(mock_request, oauth, MagicMock(), service)
    assert response.status_code == 403
    oauth.set_auth_cookie.assert_not_called()
    assert "login_failed stage=finish reason=login_denied" in caplog.text
    assert "private-" not in caplog.text


async def test_changed_return_url_cannot_reuse_verifier(
    oauth_instance: Oauth,
    mock_request: MagicMock,
    mock_http_session: AsyncMock,
) -> None:
    start = oauth_instance.redirect("https://app.mock-cookie.com")
    state = URL(start.headers["location"]).query["state"]
    cookies = SimpleCookie(start.headers["set-cookie"])
    mock_request.cookies = {key: value.value for key, value in cookies.items()}
    mock_request.query_params = {"code": "test-code", "state": state + "other"}
    with pytest.raises(OauthError, match="missing_verifier"):
        await oauth_instance.callback(mock_request)
    mock_http_session.post.assert_not_called()


async def test_oauth_fetch_token_client_error(
    oauth_instance: Oauth,
    mock_request: MagicMock,
    mock_http_session: AsyncMock,
) -> None:
    mock_response_obj = MagicMock()
    mock_response_obj.raise_for_status.side_effect = ClientResponseError(
        request_info=MagicMock(), history=(), status=400, message="Bad Request"
    )
    mock_http_session.post.return_value.__aenter__.return_value = mock_response_obj

    data = {"grant_type": "authorization_code"}
    with pytest.raises(OauthError):
        await oauth_instance._fetch_token(data)


async def test_oauth_fetch_token_json_error(
    oauth_instance: Oauth,
    mock_request: MagicMock,
    mock_http_session: AsyncMock,
) -> None:
    mock_response_obj = MagicMock()
    mock_response_obj.json.side_effect = ValueError("Invalid JSON")
    mock_response_obj.raise_for_status.return_value = None
    mock_http_session.post.return_value.__aenter__.return_value = mock_response_obj

    data = {"grant_type": "authorization_code"}
    with pytest.raises(OauthError):
        await oauth_instance._fetch_token(data)


async def test_oauth_fetch_token_key_error(
    oauth_instance: Oauth,
    mock_request: MagicMock,
    mock_http_session: AsyncMock,
) -> None:
    mock_response_obj = MagicMock()
    mock_response_obj.json.return_value = {"wrong_key": "value"}
    mock_response_obj.raise_for_status.return_value = None
    mock_http_session.post.return_value.__aenter__.return_value = mock_response_obj

    data = {"grant_type": "authorization_code"}
    with pytest.raises(OauthError):
        await oauth_instance._fetch_token(data)


@pytest.mark.parametrize(
    "hostname,expected",
    [
        ("app.mock-cookie.com", True),
        ("app.mock-cookie.com:443", True),
        ("APP.MOCK-COOKIE.COM.:443", True),
        ("mock-cookie.com", True),
        ("alias.apps.apolo.us", False),
        ("evil-mock-cookie.com", False),
    ],
)
def test_oauth_cookie_domain_coverage(
    oauth_instance: Oauth, hostname: str, expected: bool
) -> None:
    assert oauth_instance.covers_hostname(hostname) is expected
