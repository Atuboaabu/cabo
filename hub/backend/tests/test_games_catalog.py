from conftest import add_game


def test_catalog_lists_only_public_games_without_secrets(client):
    add_game(client, slug="cabo", status="live", sort_order=2, service_key="hubk_cabo")
    add_game(
        client, slug="splendor", status="soon", sort_order=1, service_key="hubk_splendor"
    )
    add_game(
        client, slug="secret", status="hidden", sort_order=0, service_key="hubk_secret"
    )

    response = client.get("/v1/games")
    assert response.status_code == 200
    body = response.json()

    assert [game["slug"] for game in body] == ["splendor", "cabo"]
    for game in body:
        assert "service_key_digest" not in game
        assert "allowed_return_origins" not in game
        assert game["status"] in ("live", "soon")
