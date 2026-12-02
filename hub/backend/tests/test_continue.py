from conftest import GAME_ORIGIN, ORIGIN, add_game, login, register


def test_continue_requires_session(client):
    response = client.get("/v1/auth/continue")
    assert response.status_code == 401
    assert response.json()["code"] == "SESSION_INVALID"


def test_continue_default_target(client, email_sender):
    register(client, email_sender)
    login(client)

    response = client.get("/v1/auth/continue")
    assert response.status_code == 200
    assert response.json()["redirect_to"] == f"{ORIGIN}/index.html"


def test_continue_allows_registered_game_origin(client, email_sender):
    add_game(client, origins=[GAME_ORIGIN])
    register(client, email_sender)
    login(client)

    target = f"{GAME_ORIGIN}/room/ABC123?from=hub"
    response = client.get("/v1/auth/continue", params={"return_to": target})
    assert response.status_code == 200
    assert response.json()["redirect_to"] == target


def test_continue_allows_hub_own_origin(client, email_sender):
    register(client, email_sender)
    login(client)

    target = f"{ORIGIN}/index.html?tab=library"
    response = client.get("/v1/auth/continue", params={"return_to": target})
    assert response.status_code == 200
    assert response.json()["redirect_to"] == target


def test_continue_rejects_unregistered_origins(client, email_sender):
    add_game(client, origins=[GAME_ORIGIN])
    register(client, email_sender)
    login(client)

    bad_targets = [
        "https://evil.example.com/steal",
        f"{GAME_ORIGIN}.evil.example.com/",
        "javascript:alert(1)",
        "//evil.example.com/path",
        "http://localhost:5173@evil.example.com/",
    ]
    for target in bad_targets:
        response = client.get("/v1/auth/continue", params={"return_to": target})
        assert response.status_code == 400, target
        assert response.json()["code"] == "INVALID_RETURN_TARGET", target


def test_continue_rejects_hidden_game_origin(client, email_sender):
    add_game(client, slug="secret", status="hidden", origins=["http://secret.example.com"])
    register(client, email_sender)
    login(client)

    response = client.get(
        "/v1/auth/continue",
        params={"return_to": "http://secret.example.com/play"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_RETURN_TARGET"
