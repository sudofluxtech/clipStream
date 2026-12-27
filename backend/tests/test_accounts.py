from .conftest import PASSWORD


def test_health_and_diagnostic_headers(world):
    response = world.client.get("/api/health/")
    assert response.status_code == 200 and response.json()["status"] == "ok"
    ready = world.client.get("/api/health/ready/")
    assert ready.status_code == 200, ready.text
    assert ready.headers["x-instance"] == ready.json()["instance"]
    assert len(ready.headers["x-request-id"]) == 32


def test_request_units_are_measured(world):
    """The load-test results depend on this header being a real measurement."""
    world.user("alice")
    assert float(world.client.get("/api/users/alice/").headers["x-request-charge"]) > 0


def test_register_login_and_me(world):
    alice = world.user("Alice")
    me = alice.get("/api/auth/me/").json()
    assert (me["username"], me["email"], me["id"]) == ("Alice", "alice@example.com", alice.uid)
    assert "password_hash" not in me


def test_weak_passwords_are_rejected(world):
    for password in ("123", "1234567890", "password123", "my-bobby-pass"):
        body = {"username": "bobby", "email": "b@example.com", "password": password}
        response = world.client.post("/api/auth/register/", json=body)
        assert response.status_code == 400 and "password" in response.json(), password


def test_username_and_email_are_unique_ignoring_case(world):
    world.user("alice")
    taken_name = {"username": "ALICE", "email": "new@example.com", "password": PASSWORD}
    assert "username" in world.client.post("/api/auth/register/", json=taken_name).json()
    taken_email = {"username": "someone", "email": "ALICE@example.com", "password": PASSWORD}
    assert "email" in world.client.post("/api/auth/register/", json=taken_email).json()
    # The failed attempts must not have reserved anything.
    retry = {"username": "someone", "email": "new@example.com", "password": PASSWORD}
    assert world.client.post("/api/auth/register/", json=retry).status_code == 201


def test_login_failures_look_the_same(world):
    world.user("alice")
    wrong = world.client.post("/api/auth/token/", json={"username": "alice", "password": "wrong"})
    unknown = world.client.post("/api/auth/token/", json={"username": "a/b?c#", "password": "wrong"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_token_types_cannot_be_swapped(world):
    alice = world.user()
    refreshed = world.client.post("/api/auth/token/refresh/", json={"refresh": alice.tokens["refresh"]})
    assert refreshed.status_code == 200 and refreshed.json()["access"]
    assert world.client.post("/api/auth/token/refresh/", json={"refresh": alice.tokens["access"]}).status_code == 401
    bearer = {"Authorization": f"Bearer {alice.tokens['refresh']}"}
    assert world.client.get("/api/auth/me/", headers=bearer).status_code == 401
    assert world.client.get("/api/auth/me/").status_code == 401


def test_edit_profile_and_move_email(world):
    alice, bob = world.user("alice"), world.user("bob")
    assert alice.patch("/api/auth/me/", {"bio": "Hello"}).json()["bio"] == "Hello"
    assert bob.patch("/api/auth/me/", {"email": "alice@example.com"}).status_code == 400
    assert alice.patch("/api/auth/me/", {"email": "new@example.com"}).json()["email"] == "new@example.com"
    # Alice's old address is free again.
    assert bob.patch("/api/auth/me/", {"email": "alice@example.com"}).status_code == 200


def test_public_profile_counts_only_visible_videos(world):
    alice, bob = world.user("alice"), world.user("bob")
    video = alice.video()
    alice.upload("still processing")
    bob.post(f"/api/videos/{video}/like/")
    data = world.client.get("/api/users/Alice/").json()
    assert (data["video_count"], data["total_likes"]) == (1, 1)
    assert "email" not in data and "password_hash" not in data
    assert world.client.get("/api/users/nobody/").status_code == 404
