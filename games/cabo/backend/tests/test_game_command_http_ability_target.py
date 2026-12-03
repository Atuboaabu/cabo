import uuid
from contextlib import contextmanager
from unittest import mock

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (GameCard, GameCommandRequest,
                        GameTurnAbility, UserAccount)
from app.services import game_command, hub_identity
from test_game_turn_orchestrator import (discard_with_ability, engine,
                                         game_fixture, get_ability_reveal,
                                         get_decision_context,
                                         hand_cards_by_position)

ORIGIN = settings.allowed_origins[0]


@pytest.fixture
def command_engine(monkeypatch):
    # Command executors open their own Session(engine); bind them to the test DB.
    monkeypatch.setattr(game_command, "engine", engine)


@contextmanager
def _auth_tokens(fixture, seats):
    tokens = {}
    registry = {}
    with Session(engine) as session:
        for seat in seats:
            account = session.get(UserAccount, fixture.account_by_seat[seat])
            assert account is not None
            token = f"test-hub-session-{uuid.uuid4()}"
            registry[token] = hub_identity.HubIdentity(
                user_id=account.hub_user_id,
                display_name=account.username,
            )
            tokens[seat] = token
    with mock.patch.object(hub_identity, "verify_session", registry.get):
        yield tokens


def _confirm(client, fixture, token, body):
    return client.post(
        f"/games/{fixture.game_session_id}/commands/confirm-ability-target",
        json=body,
        headers={
            "origin": ORIGIN,
            "cookie": f"hub_session_token={token}",
        },
    )


def test_http_spy_confirm_accepts_string_uuid_body(client, command_engine):
    with game_fixture(main_card_value=9) as fixture:
        assert discard_with_ability(
            fixture, uuid.uuid4(), "Spy"
        ).status == "Accepted"

        context = get_decision_context(fixture)
        assert context.ability_targets is not None
        decision_token = context.ability_targets.decision_token
        target_owner = fixture.account_by_seat[1]
        target_value = hand_cards_by_position(fixture, seat=1)[2].value

        with _auth_tokens(fixture, (0, 1)) as tokens:
            response = _confirm(client, fixture, tokens[0], {
                "request_id": str(uuid.uuid4()),
                "decision_token": str(decision_token),
                "target": {
                    "kind": "SpyTarget",
                    "owner_account_id": str(target_owner),
                    "position": 2,
                },
            })

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "Accepted"
        assert payload["replayed"] is False
        assert "value" not in payload

        reveal = get_ability_reveal(fixture)
        assert reveal.ability_type == "Spy"
        assert reveal.target_owner_account_id == target_owner
        assert reveal.target_position == 2
        assert reveal.value == target_value
        assert hand_cards_by_position(fixture, seat=1)[2].face_up is False


def test_http_swap_confirm_accepts_string_uuid_body(client, command_engine):
    with game_fixture(main_card_value=11) as fixture:
        with Session(engine) as session:
            own_card = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[
                        fixture.acting_seat
                    ],
                    GameCard.location == "Hand",
                    GameCard.position == 0,
                )
            ).scalar_one()
            own_card.face_up = True
            session.commit()

            own_card_id = own_card.id
            own_card_value = own_card.value

            other_card = session.execute(
                select(GameCard).where(
                    GameCard.game_session_id == fixture.game_session_id,
                    GameCard.game_round_id == fixture.game_round_id,
                    GameCard.owner_game_player_id == fixture.player_by_seat[1],
                    GameCard.location == "Hand",
                    GameCard.position == 1,
                )
            ).scalar_one()
            other_card_id = other_card.id
            other_card_value = other_card.value

        assert discard_with_ability(
            fixture, uuid.uuid4(), "Swap"
        ).status == "Accepted"

        context = get_decision_context(fixture)
        assert context.ability_targets is not None
        assert context.ability_targets.ability_type == "Swap"
        decision_token = context.ability_targets.decision_token

        with _auth_tokens(fixture, (0, 1)) as tokens:
            with mock.patch(
                "app.routers.game.notification_game_swapped",
                new=mock.AsyncMock()
            ) as swapped_notice:
                response = _confirm(client, fixture, tokens[0], {
                    "request_id": str(uuid.uuid4()),
                    "decision_token": str(decision_token),
                    "target": {
                        "kind": "SwapTargets",
                        "own_position": 0,
                        "other_owner_account_id": str(
                            fixture.account_by_seat[1]
                        ),
                        "other_position": 1,
                    },
                })

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "Accepted"
        assert payload["replayed"] is False
        assert payload["swap"] == {
            "actor_account_id": str(fixture.account_by_seat[0]),
            "own_position": 0,
            "other_owner_account_id": str(fixture.account_by_seat[1]),
            "other_position": 1,
        }
        # Everyone connected must be able to see the swap happen: both
        # players and both endpoint positions, never card values.
        swapped_notice.assert_awaited_once_with(
            fixture.game_session_id,
            payload["state_revision"],
            fixture.account_by_seat[0],
            0,
            fixture.account_by_seat[1],
            1,
        )

        with Session(engine) as session:
            swapped_own_card = session.get(GameCard, own_card_id)
            swapped_other_card = session.get(GameCard, other_card_id)
            assert swapped_own_card is not None
            assert swapped_other_card is not None

            assert (
                swapped_own_card.owner_game_player_id
                == fixture.player_by_seat[1]
            )
            assert swapped_own_card.position == 1
            assert swapped_own_card.value == own_card_value

            assert (
                swapped_other_card.owner_game_player_id
                == fixture.player_by_seat[fixture.acting_seat]
            )
            assert swapped_other_card.position == 0
            assert swapped_other_card.value == other_card_value

            ability = session.execute(
                select(GameTurnAbility).where(
                    GameTurnAbility.game_session_id
                    == fixture.game_session_id
                )
            ).scalar_one()
            assert ability.ability_type == "Swap"
            assert ability.confirmed_at is not None
            assert ability.ended_at is not None


def test_http_non_actor_confirm_rejected_without_side_effects(
    client, command_engine
):
    with game_fixture(main_card_value=9) as fixture:
        assert discard_with_ability(
            fixture, uuid.uuid4(), "Spy"
        ).status == "Accepted"

        context = get_decision_context(fixture)
        assert context.ability_targets is not None
        decision_token = context.ability_targets.decision_token

        with _auth_tokens(fixture, (0, 1)) as tokens:
            rejected = _confirm(client, fixture, tokens[1], {
                "request_id": str(uuid.uuid4()),
                "decision_token": str(decision_token),
                "target": {
                    "kind": "SpyTarget",
                    "owner_account_id": str(fixture.account_by_seat[0]),
                    "position": 1,
                },
            })
            assert rejected.status_code == 200
            rejected_payload = rejected.json()
            assert rejected_payload["status"] == "Rejected"
            assert rejected_payload["reason"] == "REQUESTER_WRONG"

            accepted = _confirm(client, fixture, tokens[0], {
                "request_id": str(uuid.uuid4()),
                "decision_token": str(decision_token),
                "target": {
                    "kind": "SpyTarget",
                    "owner_account_id": str(fixture.account_by_seat[1]),
                    "position": 2,
                },
            })

        assert accepted.status_code == 200
        assert accepted.json()["status"] == "Accepted"

        reveal = get_ability_reveal(fixture)
        assert reveal.ability_type == "Spy"
        assert reveal.target_position == 2


def test_http_confirm_keeps_strict_int_and_uuid_format(client, command_engine):
    with game_fixture(main_card_value=9) as fixture:
        assert discard_with_ability(
            fixture, uuid.uuid4(), "Spy"
        ).status == "Accepted"

        context = get_decision_context(fixture)
        assert context.ability_targets is not None
        decision_token = str(context.ability_targets.decision_token)
        owner = str(fixture.account_by_seat[1])

        bad_bodies = {
            "spy position as string": {
                "kind": "SpyTarget",
                "owner_account_id": owner,
                "position": "2",
            },
            "swap positions as strings": {
                "kind": "SwapTargets",
                "own_position": "0",
                "other_owner_account_id": owner,
                "other_position": "1",
            },
            "owner is not a uuid": {
                "kind": "SpyTarget",
                "owner_account_id": "not-a-uuid",
                "position": 2,
            },
            "owner is an int": {
                "kind": "SpyTarget",
                "owner_account_id": 123,
                "position": 2,
            },
        }

        rejected_request_ids = []
        with _auth_tokens(fixture, (0, 1)) as tokens:
            for label, target in bad_bodies.items():
                request_id = uuid.uuid4()
                rejected_request_ids.append(request_id)
                response = _confirm(client, fixture, tokens[0], {
                    "request_id": str(request_id),
                    "decision_token": decision_token,
                    "target": target,
                })
                assert response.status_code == 422, label

            accepted = _confirm(client, fixture, tokens[0], {
                "request_id": str(uuid.uuid4()),
                "decision_token": decision_token,
                "target": {
                    "kind": "SpyTarget",
                    "owner_account_id": owner,
                    "position": 2,
                },
            })

        assert accepted.status_code == 200
        assert accepted.json()["status"] == "Accepted"

        with Session(engine) as session:
            for request_id in rejected_request_ids:
                created = session.execute(
                    select(GameCommandRequest).where(
                        GameCommandRequest.request_id == request_id
                    )
                ).scalar_one_or_none()
                assert created is None
