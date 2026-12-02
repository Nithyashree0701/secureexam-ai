import os

os.environ.setdefault("SECRET_KEY", "test-key")

from app import app


def test_form_post_without_token_is_rejected():
    client = app.test_client()
    response = client.post("/login", data={"email": "a@example.com", "password": "x"})
    assert response.status_code == 302            # sent back by the CSRF handler, not processed
    with client.session_transaction() as s:
        assert "user_id" not in s


def test_api_post_without_token_is_rejected():
    client = app.test_client()
    response = client.post("/api/violation", json={"type": "TAB_SWITCH"})
    assert response.status_code == 400