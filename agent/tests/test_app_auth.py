from typing import Annotated

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth import CurrentUser, InvalidToken, current_user, verify_token
from app.config import Settings
from tests.conftest import TEST_JWT_SECRET, TEST_SERVICE_TOKEN, make_token


def test_valid_token_gives_user_from_sub(settings):
    user = verify_token(make_token(1001, "eval_alice"), settings)
    assert (user.user_id, user.username, user.admin) == (1001, "eval_alice", False)


def test_admin_role(settings):
    assert verify_token(make_token(admin=True), settings).admin


@pytest.mark.parametrize("token", [
    make_token(expires_in=-10),
    make_token(secret="another-secret-0123456789abcdef0123456789"),
    make_token(issuer="someone-else"),
    "not-a-jwt",
])
def test_rejected_tokens(settings, token):
    with pytest.raises(InvalidToken):
        verify_token(token, settings)


def test_token_without_sub_is_rejected(settings):
    token = jwt.encode({"iss": "kurumistock", "exp": 9999999999}, TEST_JWT_SECRET, algorithm="HS256")
    with pytest.raises(InvalidToken):
        verify_token(token, settings)


def test_unsigned_token_is_rejected(settings):
    token = jwt.encode({"iss": "kurumistock", "sub": "1", "exp": 9999999999}, key=None, algorithm="none")
    with pytest.raises(InvalidToken):
        verify_token(token, settings)


def test_token_is_not_in_repr_and_not_compared(settings):
    token = make_token()
    user = verify_token(token, settings)
    assert token not in repr(user)
    assert user == CurrentUser(user.user_id, user.username, user.admin, "another-token")


def test_short_secrets_are_rejected():
    with pytest.raises(ValidationError):
        Settings(AGENT_SERVICE_TOKEN="short", JWT_SECRET=TEST_JWT_SECRET)


@pytest.mark.parametrize("changes", [
    {"aud": ["kurumistock-agent", "ordinary-api"]},
    {"aud": ["kurumistock-mcp", "kurumistock-internal"]},
    {"scope": "agent:propose"},
    {"scope": "agent:read admin:all"},
    {"token_use": "login"},
    {"expires_in": 601},
])
def test_delegation_boundaries(settings, changes):
    with pytest.raises(InvalidToken):
        verify_token(make_token(**changes), settings)


def test_agent_has_no_login_signing_secret(settings):
    assert "jwt_secret" not in type(settings).model_fields
    login = jwt.encode({"iss": "kurumistock", "sub": "1001", "exp": 9999999999},
                       TEST_JWT_SECRET, algorithm="HS256")
    with pytest.raises(InvalidToken):
        verify_token(login, settings)


def test_settings_repr_hides_secrets(settings):
    assert TEST_JWT_SECRET not in repr(settings) and TEST_SERVICE_TOKEN not in repr(settings)


def test_dependency_returns_401_without_valid_bearer(settings):
    app = FastAPI()
    app.state.settings = settings

    @app.get("/me")
    def me(user: Annotated[CurrentUser, Depends(current_user)]):
        return {"id": user.user_id}

    client = TestClient(app)
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/me", headers={"Authorization": f"Basic {make_token()}"}).status_code == 401
    ok = client.get("/me", headers={"Authorization": f"Bearer {make_token(42)}"})
    assert ok.status_code == 200 and ok.json() == {"id": 42}
