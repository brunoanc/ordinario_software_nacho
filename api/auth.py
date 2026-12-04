from asyncio import sleep
from time import time
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth, exceptions
from pydantic import BaseModel, EmailStr, Field, SecretStr, ValidationError

from api.errors import (
    ErrorResponse,
    ValidationErrorResponse,
    bearer_auth_response_headers,
    error_response,
    invalid_session_response,
    malformed_body_response,
)


router = APIRouter(prefix="/auth", tags=["auth"])
bearer = HTTPBearer(auto_error=False)
bearer_header = {"WWW-Authenticate": "Bearer"}

authentication_unavailable_response = error_response("Firebase Authentication is temporarily unavailable.")
credential_error_responses = {
    400: malformed_body_response,
    422: {
        "description": "The request body, email, or password is invalid.",
        "model": ErrorResponse | ValidationErrorResponse,
    },
    429: error_response("There have been too many attempts. Try again later."),
    502: error_response("Firebase Authentication returned an unexpected response or could not complete the request."),
    503: authentication_unavailable_response,
}
session_error_responses = {401: invalid_session_response, 503: authentication_unavailable_response}


class Login(BaseModel):
    email: EmailStr
    password: Annotated[SecretStr, Field(min_length=1, max_length=128)]


class Registration(Login):
    password: Annotated[SecretStr, Field(min_length=8, max_length=128)]


class Account(BaseModel):
    uid: str
    email: str


class Session(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class IdentityResult(Account):
    uid: str = Field(alias="localId")
    id_token: str = Field(alias="idToken")
    expires_in: int = Field(alias="expiresIn")


def firebase_account(request: Request, action: str, credentials: Login) -> IdentityResult:
    firebase = request.app.state.firebase

    try:
        response = firebase.identity.post(
            f"./accounts:{action}",
            params={"key": firebase.api_key},
            json={
                "email": credentials.email,
                "password": credentials.password.get_secret_value(),
                "returnSecureToken": True,
            },
        )
        payload = response.json()
    except (httpx.RequestError, ValueError):
        raise HTTPException(503, "Firebase Authentication is unavailable.") from None

    if response.is_success:
        try:
            return IdentityResult.model_validate(payload)
        except ValidationError:
            raise HTTPException(502, "Unexpected response from Firebase Authentication.") from None

    error = payload.get("error") if isinstance(payload, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    code = message.partition(" : ")[0] if isinstance(message, str) else ""

    if code == "EMAIL_EXISTS":
        raise HTTPException(409, "This email already has an account.")

    if code in {"INVALID_LOGIN_CREDENTIALS", "EMAIL_NOT_FOUND", "INVALID_PASSWORD", "USER_DISABLED"}:
        raise HTTPException(401, "Invalid email or password.", headers=bearer_header)

    if code in {"WEAK_PASSWORD", "PASSWORD_DOES_NOT_MEET_REQUIREMENTS", "INVALID_EMAIL"}:
        raise HTTPException(422, "Check the email and password requirements.")

    if response.status_code == 429 or code == "TOO_MANY_ATTEMPTS_TRY_LATER":
        raise HTTPException(429, "Too many attempts. Try again later.")

    raise HTTPException(502, "Firebase Authentication could not complete the request.")


def current_account(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Account:
    if credentials is None:
        raise HTTPException(401, "A bearer token is required.", headers=bearer_header)

    firebase = request.app.state.firebase

    try:
        claims = auth.verify_id_token(credentials.credentials, app=firebase.app, check_revoked=True)
    except (auth.InvalidIdTokenError, auth.UserDisabledError, auth.UserNotFoundError, TypeError, ValueError):
        raise HTTPException(401, "Invalid or expired token.", headers=bearer_header) from None
    except exceptions.FirebaseError:
        raise HTTPException(503, "Firebase Authentication is unavailable.") from None

    expires_at = claims.get("exp")

    # The emulator's token verifier skips expiration.
    if not isinstance(expires_at, int) or expires_at <= time() or not claims.get("email"):
        raise HTTPException(401, "Invalid or expired token.", headers=bearer_header)

    return Account(uid=claims["uid"], email=claims["email"])


@router.post(
    "/register",
    status_code=201,
    responses={**credential_error_responses, 409: error_response("The email is already registered.")},
)
def register(data: Registration, request: Request) -> Account:
    account = firebase_account(request, "signUp", data)
    return Account(uid=account.uid, email=account.email)


@router.post(
    "/login",
    responses={
        **credential_error_responses,
        401: {
            **error_response("The email or password is incorrect, or the account is disabled."),
            "headers": bearer_auth_response_headers,
        },
    },
)
def login(data: Login, request: Request, response: Response) -> Session:
    account = firebase_account(request, "signInWithPassword", data)
    response.headers["Cache-Control"] = "no-store"
    return Session(access_token=account.id_token, expires_in=account.expires_in)


@router.get("/me", responses=session_error_responses)
def me(account: Annotated[Account, Depends(current_account)], response: Response) -> Account:
    response.headers["Cache-Control"] = "no-store"
    return account


@router.post("/logout", status_code=204, responses=session_error_responses)
async def logout(account: Annotated[Account, Depends(current_account)], request: Request) -> Response:
    firebase = request.app.state.firebase

    # Firebase compares whole seconds, so revoke after the current second.
    await sleep(1 - time() % 1)

    try:
        await run_in_threadpool(auth.revoke_refresh_tokens, account.uid, app=firebase.app)
    except auth.UserNotFoundError:
        raise HTTPException(401, "Invalid or expired token.", headers=bearer_header) from None
    except exceptions.FirebaseError:
        raise HTTPException(503, "Firebase Authentication is unavailable.") from None

    return Response(status_code=204, headers={"Cache-Control": "no-store"})
