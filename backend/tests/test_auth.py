import pytest

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db


def test_liveness_endpoint(api_client):
    response = api_client.get("/api/health/")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert "X-Instance" in response.headers


def test_readiness_checks_database(api_client):
    response = api_client.get("/api/health/ready/")
    assert response.status_code == 200
    assert response.json()["database"] == "ok"


def test_register_login_and_me(api_client):
    response = api_client.post(
        "/api/auth/register/",
        {"username": "alice", "email": "Alice@Example.com", "password": PASSWORD},
        format="json",
    )
    assert response.status_code == 201
    assert "password" not in response.json()

    response = api_client.post("/api/auth/token/", {"username": "alice", "password": PASSWORD}, format="json")
    assert response.status_code == 200
    access = response.json()["access"]

    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    me = api_client.get("/api/auth/me/").json()
    assert me["username"] == "alice"
    assert me["email"] == "alice@example.com"


def test_register_rejects_weak_password(api_client):
    response = api_client.post(
        "/api/auth/register/", {"username": "bob", "email": "bob@example.com", "password": "123"}, format="json"
    )
    assert response.status_code == 400
    assert "password" in response.json()


def test_register_rejects_duplicate_email(api_client, user):
    response = api_client.post(
        "/api/auth/register/",
        {"username": "someone", "email": user.email.upper(), "password": PASSWORD},
        format="json",
    )
    assert response.status_code == 400
    assert "email" in response.json()


def test_me_requires_authentication(api_client):
    assert api_client.get("/api/auth/me/").status_code == 401


def test_invalid_login_rejected(api_client, user):
    response = api_client.post("/api/auth/token/", {"username": user.username, "password": "wrong"}, format="json")
    assert response.status_code == 401


def test_public_profile_statistics(api_client, user, make_video):
    make_video(user, like_count=3)
    make_video(user, like_count=2)
    make_video(user, is_flagged=True)
    data = api_client.get(f"/api/users/{user.username}/").json()
    assert data["video_count"] == 2
    assert data["total_likes"] == 5
    assert "email" not in data
