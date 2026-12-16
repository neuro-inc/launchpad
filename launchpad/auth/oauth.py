import base64
import hashlib
import re
import secrets
import uuid
from typing import TYPE_CHECKING, Annotated, NamedTuple
from urllib.parse import urlencode, urlsplit

import backoff
from aiohttp import (
    ClientConnectionError,
    ClientError,
    ClientResponseError,
    ClientSession,
    ClientSSLError,
    ContentTypeError,
)
from fastapi import Depends
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from launchpad.auth import AUTH_REDIRECT_HEADERS
from launchpad.auth.static_hostname import LOGIN_TTL_SECONDS
from launchpad.config import KeycloakConfig
from launchpad.hostnames import canonical_hostname


if TYPE_CHECKING:
    from launchpad.app import Launchpad


class StaticLogin(NamedTuple):
    login: str


class OauthError(Exception):
    def __init__(
        self, reason: str, *, status: int | None = None, retry_login: str | None = None
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.retry_login = retry_login


class Retry(Exception): ...


class Oauth:
    def __init__(
        self,
        http: ClientSession,
        keycloak_config: KeycloakConfig,
        cookie_domain: str,
        launchpad_domain: str,
        launchpad_app_id: uuid.UUID | None = None,
        scope: list[str] | None = None,
    ):
        self._http = http
        self._url = keycloak_config.url
        self._realm = keycloak_config.realm
        self._client_id = keycloak_config.client_id
        self._cookie_domain = f".{cookie_domain}"
        self._launchpad_domain = launchpad_domain
        self._callback_url = f"https://{self._launchpad_domain}/auth/callback"
        self._keycloak_url = f"{self._url}/realms/{self._realm}/protocol/openid-connect"
        self._token_url = f"{self._keycloak_url}/token"
        self._scope = " ".join(
            scope or ["openid", "profile", "email", "offline_access"]
        )
        if not launchpad_app_id:
            launchpad_app_id = uuid.uuid4()
        self._cookie_token = f"launchpad-{launchpad_app_id.hex}-token"
        self._cookie_code_verifier = f"launchpad-{launchpad_app_id.hex}-code-verifier"

    @property
    def auth_base_url(self) -> str:
        return self._callback_url.rsplit("/", 1)[0]

    def covers_hostname(self, hostname: str) -> bool:
        host = canonical_hostname(hostname)
        domain = canonical_hostname(self._cookie_domain.lstrip("."))
        return host == domain or host.endswith(f".{domain}")

    def _verifier_key(self, state: str) -> str:
        # Bind the cookie to the entire state, including the return URL.
        digest = hashlib.sha256(state.encode()).hexdigest()[:32]
        prefix = "__Host-" if ".static." in state else ""
        return f"{prefix}{self._cookie_code_verifier}-{digest}"

    def redirect(
        self,
        original_redirect_uri: str,
    ) -> RedirectResponse:
        target = base64.urlsafe_b64encode(original_redirect_uri.encode()).decode()
        # Match accessCodeLifespanLogin in the Keycloak realm.
        return self._redirect(target, max_age=1800)

    def redirect_static(self, login: str, *, retry: bool = False) -> RedirectResponse:
        return self._redirect(f"static.{login}", max_age=LOGIN_TTL_SECONDS, retry=retry)

    def _redirect(
        self, target: str, *, max_age: int, retry: bool = False
    ) -> RedirectResponse:
        code_verifier = secrets.token_urlsafe(32)
        code_challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        state = f"{secrets.token_urlsafe(16)}.{target}"

        if retry:
            state = f"retry-{state}"

        auth_url = f"{self._keycloak_url}/auth?" + urlencode(
            {
                "client_id": self._client_id,
                "response_type": "code",
                "scope": self._scope,
                "redirect_uri": self._callback_url,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "state": state,
                **({"prompt": "login"} if retry else {}),
            }
        )

        response = RedirectResponse(url=auth_url, headers=AUTH_REDIRECT_HEADERS)
        key = self._verifier_key(state)
        host_only = key.startswith("__Host-")
        response.set_cookie(
            key,
            code_verifier,
            domain=None if host_only else self._cookie_domain,
            path="/" if host_only else "/auth",
            max_age=max_age,
            secure=True,
            httponly=True,
        )
        return response

    def get_token_from_cookie(self, request: Request) -> str | None:
        return request.cookies.get(self._cookie_token)

    def _target(self, state: str) -> str | StaticLogin:
        try:
            target = state.split(".", 1)[1]
            if target.startswith("static."):
                return StaticLogin(target.removeprefix("static."))
            original_url = base64.urlsafe_b64decode(target).decode()
            parsed = urlsplit(original_url)
            if parsed.scheme != "https" or not self.covers_hostname(parsed.netloc):
                raise ValueError
            return original_url
        except (ValueError, IndexError):
            raise OauthError("invalid_state") from None

    async def callback(self, request: Request) -> tuple[str | StaticLogin, str]:
        code = request.query_params.get("code")
        state = request.query_params.get("state")
        if "error" in request.query_params:
            raise OauthError("provider_error")
        if not state:
            raise OauthError("missing_state")
        if not code:
            raise OauthError("missing_code")
        code_verifier = request.cookies.get(self._verifier_key(state))
        if not code_verifier:
            # Only a first attempt can restart. Never exchange the unverified code.
            first = re.fullmatch(
                r"[A-Za-z0-9_-]{22}\.static\.([A-Za-z0-9_-]{43})", state
            )
            raise OauthError(
                "missing_verifier", retry_login=first[1] if first else None
            )
        destination = self._target(state)

        data = {
            "grant_type": "authorization_code",
            "client_id": self._client_id,
            "code": code,
            "redirect_uri": self._callback_url,
            "code_verifier": code_verifier,
        }
        try:
            access_token = await self._fetch_token(data)
        except ClientSSLError as error:
            raise OauthError("tls_error") from error
        except (ClientError, TimeoutError, Retry) as error:
            raise OauthError("token_unavailable") from error

        return destination, access_token

    def set_auth_cookie(self, response: Response, access_token: str) -> None:
        self._set_cookie(response, key=self._cookie_token, value=access_token)

    def _delete_verifier(self, response: Response, key: str) -> None:
        host_only = key.startswith("__Host-")
        response.delete_cookie(
            key,
            domain=None if host_only else self._cookie_domain,
            path="/" if host_only else "/auth",
            secure=True,
            httponly=True,
        )

    def clear_verifier(self, request: Request, response: Response) -> None:
        state = request.query_params.get("state")
        if state and (key := self._verifier_key(state)) in request.cookies:
            self._delete_verifier(response, key)

    def logout(self, request: Request, response: Response) -> None:
        for key in request.cookies:
            if re.fullmatch(
                rf"(?:__Host-)?{self._cookie_code_verifier}-[0-9a-f]{{32}}", key
            ):
                self._delete_verifier(response, key)
        for cookie in (self._cookie_token, self._cookie_code_verifier):
            response.delete_cookie(
                key=cookie, domain=self._cookie_domain, secure=True, httponly=True
            )

    @backoff.on_exception(
        wait_gen=backoff.expo,
        exception=(ClientConnectionError, Retry),
        max_tries=3,
        logger=None,
        giveup=lambda error: isinstance(error, ClientSSLError),
    )
    async def _fetch_token(self, data: dict[str, str]) -> str:
        async with self._http.post(self._token_url, data=data) as response:
            try:
                response.raise_for_status()
            except ClientResponseError as e:
                if e.status >= 500:
                    raise Retry()
                raise OauthError("token_rejected", status=e.status) from e
            try:
                token_data = await response.json()
                token = token_data["access_token"]
            except (ContentTypeError, TypeError, ValueError, KeyError):
                raise OauthError("invalid_token_response") from None
            if not isinstance(token, str) or not token.strip():
                raise OauthError("invalid_token_response")
            return token

    def _set_cookie(
        self,
        response: Response,
        key: str,
        value: str,
    ) -> None:
        response.set_cookie(
            key=key,
            value=value,
            domain=self._cookie_domain,
            secure=True,
            httponly=True,
        )


def dep_oauth(request: Request) -> Oauth:
    app: "Launchpad" = request.app
    return app.oauth


DepOauth = Annotated[Oauth, Depends(dep_oauth)]
