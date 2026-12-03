from uuid import UUID
from dataclasses import dataclass
from sqlalchemy.orm import Session
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from datetime import datetime, timezone

from app.models import (GameCommandRequest, UserAccount, GamePlayer,
                        GameSession)
from app.schemas import (InitialPeekCommandPayload, InitialPeekCompleteResult,
                         InitialPeekCommandOutcome, InitialPeekCompleteCommandOutcome,
                         ReadyForNextRoundCommandOutcome,
                         DrawPilePrivateViewCommandOutCome, TakeFromDiscardPileCommandOutcome,
                         CallCaboCommandOutcome,
                         SingleCardReplaceCommandOutcome, SingleCardReplaceCommandPayload,
                         DiscardDrawPileCardCommandOutcome,
                         MultiCardReplaceCommandPayload,
                         MultiCardReplaceCommandOutcome,
                         CompleteReplacePlacementCommandPayload,
                         CompleteReplacePlacementCommandOutcome,
                         DiscardDrawPileCardWithAbilityCommandPayload,
                         DiscardDrawPileCardWithAbilityCommandOutcome,
                         ConfirmAbilityTargetCommandPayload,
                         ConfirmAbilityTargetCommandOutcome,
                         SwapExecutedView,
                         EndAbilityCommandPayload,
                         EndAbilityCommandOutcome,
                         UndoAbilityDiscardCommandPayload,
                         UndoAbilityDiscardCommandOutcome)
from app.services import game_context, game, game_turn, auth
from app.exc import exceptions
from app.database import engine

def normalize_command_payload(
    command_type: str,
    payload: dict
)->dict:
    if command_type == "InitialPeek":
        return InitialPeekCommandPayload.model_validate(
            payload
        ).model_dump()
    elif command_type in (
        "CompleteInitialPeek",
        "ReadyForNextRound",
        "DrawFromDrawPile",
        "TakeFromDiscardPile",
        "DiscardDrawPileCard",
        "CallCabo",
    ):
        return {}
    elif command_type == "SingleCardReplace":
        return SingleCardReplaceCommandPayload.model_validate(
            payload
        ).model_dump()
    elif command_type == "MultiCardReplace":
        validated_payload = MultiCardReplaceCommandPayload.model_validate(
            payload
        )
        return {
            "positions": sorted(validated_payload.positions)
        }
    elif command_type == "CompleteReplacePlacement":
        validated_payload = CompleteReplacePlacementCommandPayload.model_validate(
            payload
        )
        return {
            "decision_token": str(validated_payload.decision_token),
            "choice": validated_payload.choice.model_dump(mode="json"),
        }
    elif command_type == "DiscardDrawPileCardWithAbility":
        return DiscardDrawPileCardWithAbilityCommandPayload.model_validate(
            payload
        ).model_dump()
    elif command_type == "ConfirmAbilityTarget":
        validated_payload = ConfirmAbilityTargetCommandPayload.model_validate(
            payload
        )
        return {
            "decision_token": str(validated_payload.decision_token),
            "target": validated_payload.target.model_dump(mode="json"),
        }
    elif command_type in ("EndAbility", "UndoAbilityDiscard"):
        validated_payload = (
            EndAbilityCommandPayload.model_validate(payload)
            if command_type == "EndAbility"
            else UndoAbilityDiscardCommandPayload.model_validate(payload)
        )
        return {
            "decision_token": str(validated_payload.decision_token),
        }
    raise ValueError("Unsupported command type")

def get_command_request(
    session: Session,
    game_session_id: UUID,
    account_id: UUID,
    request_id: UUID
)->GameCommandRequest | None:
    return session.execute(
        select(GameCommandRequest).where(
            GameCommandRequest.game_session_id == game_session_id,
            GameCommandRequest.account_id == account_id,
            GameCommandRequest.request_id == request_id
        )
    ).scalar_one_or_none()

def is_same_command_request(
    existing_request: GameCommandRequest,
    command_type: str,
    normalized_payload: dict
)->bool:
    return (
        existing_request.command_type == command_type and 
        existing_request.request_payload == normalized_payload
    )

@dataclass(frozen=True)
class CommandRequestLookup:
    created: bool
    request: GameCommandRequest

def create_pending_command_request(
    session: Session,
    game_session_id: UUID,
    account_id: UUID,
    request_id: UUID,
    command_type: str,
    normalized_payload: dict
)->CommandRequestLookup:
    created_result = session.execute(
        insert(GameCommandRequest).values(
            game_session_id=game_session_id,
            account_id=account_id,
            request_id=request_id,
            command_type=command_type,
            status="Pending",
            request_payload=normalized_payload,
        ).on_conflict_do_nothing(
            constraint="uq_game_command_requests_identity"
        ).returning(
            GameCommandRequest
        )
    ).scalar_one_or_none()

    if created_result is not None:
        return CommandRequestLookup(
            created=True,
            request=created_result
        )
    
    existing_result = get_command_request(
        session,
        game_session_id,
        account_id,
        request_id
    )
    if existing_result is None:
        raise RuntimeError(
            "Conflicting command request could not be found"
        )
    
    return CommandRequestLookup(
        created=False,
        request=existing_result
    )

BUSINESS_REJECTIONS = {
    exceptions.GameAlreadyEndedException: "GAME_ENDED",
    exceptions.InvalidGameStateException: "INVALID_GAME_STATE",
    exceptions.InitialPeekExpiredException: "INITIAL_PEEK_EXPIRED",
    exceptions.InitialPeekCompletedException: "INITIAL_PEEK_COMPLETED",
    exceptions.InvalidPeekTargetException: "INVALID_PEEK_TARGET",
    exceptions.RepeatedPeekException: "REPEATED_PEEK",
    exceptions.InitialPeekCountExceedException: "PEEK_LIMIT_EXCEEDED",
    exceptions.RequesterWrongException: "REQUESTER_WRONG",
    exceptions.DrawPileExhaustedException: "DRAWPILE_EXHAUSTED",
    exceptions.GameTurnTimeoutException: "GAMETURN_TIMEOUT",
    exceptions.GameTurnStateErrorException: "GAMETURN_STATE_ERROR",
    exceptions.NoDiscardPileException: "NO_DISCARDPILE",
    exceptions.InvalidReplaceTargetException: "INVALID_REPLACE_TARGET",
    exceptions.InvalidDiscardSourceException: "INVALID_DISCARD_SOURCE",
    exceptions.InvalidReplaceTargetsException: "INVALID_REPLACE_TARGETS",
    exceptions.ReplaceDecisionTokenMismatchException: "REPLACE_DECISION_STALE",
    exceptions.InvalidReplacePlacementException: "INVALID_REPLACE_PLACEMENT",
    exceptions.InvalidAbilityCardException: "INVALID_ABILITY_CARD",
    exceptions.NoLegalAbilityTargetException: "NO_LEGAL_ABILITY_TARGET",
    exceptions.AbilityDecisionTokenMismatchException: "ABILITY_DECISION_STALE",
    exceptions.InvalidAbilityTargetException: "INVALID_ABILITY_TARGET",
    exceptions.AbilityWindowExpiredException: "ABILITY_WINDOW_EXPIRED",
    exceptions.AbilityUndoNotAllowedException: "ABILITY_UNDO_NOT_ALLOWED",
    exceptions.AbilityUndoDiscardChangedException: "ABILITY_UNDO_DISCARD_CHANGED",
    exceptions.CaboAlreadyCalledException: "CABO_ALREADY_CALLED",
    exceptions.CaboNotAllowedException: "CABO_NOT_ALLOWED",
    exceptions.RoundIntermissionException: "ROUND_INTERMISSION",
}

def initial_peek_command(
    session: Session,
    game_session_id: UUID,
    user_account: UserAccount,
    request_id: UUID,
    position: int
)->InitialPeekCommandOutcome:
    try:
        payload = normalize_command_payload(
            "InitialPeek",
            {"position": position}
        )

        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()
    
        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "InitialPeek",
            payload
        )

        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "InitialPeek",
                payload
            ):
                outcome = InitialPeekCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = InitialPeekCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = InitialPeekCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason")
                )

            session.commit()
            return outcome
        try:
            peek_result = game.apply_initial_peek(
                session,
                user_account,
                game_session_id,
                position
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return InitialPeekCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {
            "position": peek_result.position,
            "remaining_peek_count": peek_result.remaining_peek_count
        }
        session.commit()

        return InitialPeekCommandOutcome(
            status="Accepted",
            replayed=False,
            peek_result=(
                peek_result
                if peek_result.deadline_at > datetime.now(timezone.utc)
                else None
            ),
        )

    except Exception:
        session.rollback()
        raise

def _attach_state_revision(
    session: Session,
    game_session_id: UUID,
    outcome
):
    outcome.state_revision = session.execute(
        select(GameSession.state_revision).where(
            GameSession.id == game_session_id
        )
    ).scalar_one_or_none()
    return outcome

def execute_initial_peek_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
    position: int
)->InitialPeekCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = initial_peek_command(
            session,
            game_session_id,
            user,
            request_id,
            position
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def complete_initial_peek_command(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    request_id: UUID
)->InitialPeekCompleteCommandOutcome:
    try:
        payload = normalize_command_payload(
            "CompleteInitialPeek",
            {}
        )
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()
    
        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "CompleteInitialPeek",
            payload
        )

        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "CompleteInitialPeek",
                payload
            ):
                outcome = InitialPeekCompleteCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = InitialPeekCompleteCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = InitialPeekCompleteCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason"),
                    complete_result=(
                        InitialPeekCompleteResult.model_validate(
                            request.result_payload
                        )
                        if request.status == "Accepted"
                        else None
                    )
                )

            session.commit()
            return outcome
        try:
            complete_result = game.apply_complete_initial_peek(
                session,
                user_account,
                game_session_id
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return InitialPeekCompleteCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {
            "all_players_completed": complete_result.all_players_completed,
        }
        session.commit()

        return InitialPeekCompleteCommandOutcome(
            status="Accepted",
            replayed=False,
            complete_result=complete_result
        )

    except Exception:
        session.rollback()
        raise

def execute_complete_initial_peek_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
)->InitialPeekCompleteCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = complete_initial_peek_command(
            session,
            user,
            game_session_id,
            request_id
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def ready_for_next_round_command(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    request_id: UUID,
)->ReadyForNextRoundCommandOutcome:
    try:
        payload = normalize_command_payload(
            "ReadyForNextRound",
            {}
        )
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()

        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "ReadyForNextRound",
            payload
        )

        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "ReadyForNextRound",
                payload
            ):
                outcome = ReadyForNextRoundCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = ReadyForNextRoundCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = ReadyForNextRoundCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason")
                )

            session.commit()
            return outcome
        try:
            ready_result = game.apply_ready_for_next_round(
                session,
                user_account,
                game_session_id
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return ReadyForNextRoundCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {
            "all_players_ready": ready_result.all_players_ready,
        }
        session.commit()

        return ReadyForNextRoundCommandOutcome(
            status="Accepted",
            replayed=False,
            ready_result=ready_result
        )

    except Exception:
        session.rollback()
        raise

def execute_ready_for_next_round_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
)->ReadyForNextRoundCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = ready_for_next_round_command(
            session,
            user,
            game_session_id,
            request_id
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def draw_from_drawpile_command(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    request_id: UUID
)->DrawPilePrivateViewCommandOutCome:
    try:
        payload = normalize_command_payload(
            "DrawFromDrawPile",
            {}
        )
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()
    
        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "DrawFromDrawPile",
            payload
        )

        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "DrawFromDrawPile",
                payload
            ):
                outcome = DrawPilePrivateViewCommandOutCome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = DrawPilePrivateViewCommandOutCome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = DrawPilePrivateViewCommandOutCome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason"),
                )

            session.commit()
            return outcome
        try:
            draw_pile_result = game.apply_draw_from_drawpile(
                session,
                user_account,
                game_session_id
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return DrawPilePrivateViewCommandOutCome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        return DrawPilePrivateViewCommandOutCome(
            status="Accepted",
            replayed=False,
            draw_pile_result=draw_pile_result
        )

    except Exception:
        session.rollback()
        raise

def execute_draw_from_drawpile_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
)->DrawPilePrivateViewCommandOutCome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = draw_from_drawpile_command(
            session,
            user,
            game_session_id,
            request_id
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def take_from_discardpile_command(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    request_id: UUID
)->TakeFromDiscardPileCommandOutcome:
    try:
        payload = normalize_command_payload(
            "TakeFromDiscardPile",
            {}
        )
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()
    
        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "TakeFromDiscardPile",
            payload
        )

        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "TakeFromDiscardPile",
                payload
            ):
                outcome = TakeFromDiscardPileCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = TakeFromDiscardPileCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = TakeFromDiscardPileCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason"),
                )

            session.commit()
            return outcome
        try:
            discard_pile_result = game.apply_take_from_discardpile(
                session,
                user_account,
                game_session_id
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return TakeFromDiscardPileCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        return TakeFromDiscardPileCommandOutcome(
            status="Accepted",
            replayed=False,
            discard_pile_result=discard_pile_result
        )

    except Exception:
        session.rollback()
        raise

def execute_take_from_discardpile_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
)->TakeFromDiscardPileCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = take_from_discardpile_command(
            session,
            user,
            game_session_id,
            request_id
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def discard_draw_pile_card_command(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    request_id: UUID,
)->DiscardDrawPileCardCommandOutcome:
    try:
        payload = normalize_command_payload(
            "DiscardDrawPileCard",
            {}
        )
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()

        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "DiscardDrawPileCard",
            payload
        )

        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "DiscardDrawPileCard",
                payload
            ):
                outcome = DiscardDrawPileCardCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = DiscardDrawPileCardCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = DiscardDrawPileCardCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason"),
                )

            session.commit()
            return outcome

        try:
            completed_turn = game.apply_discard_draw_pile_card(
                session,
                user_account,
                game_session_id
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return DiscardDrawPileCardCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        game_round = game_context.get_active_round(
            session,
            game_session_id
        )
        if game_round is None:
            raise exceptions.InvalidGameStateException()

        game_turn.advance_turn_after_completion(
            session,
            game_session,
            game_round,
            completed_turn
        )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        return DiscardDrawPileCardCommandOutcome(
            status="Accepted",
            replayed=False,
        )

    except Exception:
        session.rollback()
        raise

def execute_discard_draw_pile_card_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
)->DiscardDrawPileCardCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = discard_draw_pile_card_command(
            session,
            user,
            game_session_id,
            request_id
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def call_cabo_command(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    request_id: UUID,
)->CallCaboCommandOutcome:
    try:
        payload = normalize_command_payload(
            "CallCabo",
            {}
        )
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()

        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "CallCabo",
            payload
        )

        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "CallCabo",
                payload
            ):
                outcome = CallCaboCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = CallCaboCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = CallCaboCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason"),
                )

            session.commit()
            return outcome

        try:
            completed_turn = game.apply_call_cabo(
                session,
                user_account,
                game_session_id
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return CallCaboCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        game_round = game_context.get_active_round(
            session,
            game_session_id
        )
        if game_round is None:
            raise exceptions.InvalidGameStateException()

        game_turn.advance_turn_after_completion(
            session,
            game_session,
            game_round,
            completed_turn
        )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        return CallCaboCommandOutcome(
            status="Accepted",
            replayed=False,
        )

    except Exception:
        session.rollback()
        raise

def execute_call_cabo_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
)->CallCaboCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = call_cabo_command(
            session,
            user,
            game_session_id,
            request_id
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def single_card_replace_command(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    request_id: UUID,
    position: int,
)->SingleCardReplaceCommandOutcome:
    try:
        payload = normalize_command_payload(
            "SingleCardReplace",
            {"position": position}
        )
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()
    
        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "SingleCardReplace",
            payload
        )

        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "SingleCardReplace",
                payload
            ):
                outcome = SingleCardReplaceCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = SingleCardReplaceCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = SingleCardReplaceCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason"),
                )

            session.commit()
            return outcome
        try:
            completed_turn = game.apply_single_card_replace(
                session,
                user_account,
                game_session_id,
                position
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return SingleCardReplaceCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        game_round = game_context.get_active_round(
            session,
            game_session_id
        )
        if game_round is None:
            raise exceptions.InvalidGameStateException()

        game_turn.advance_turn_after_completion(
            session,
            game_session,
            game_round,
            completed_turn
        )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        return SingleCardReplaceCommandOutcome(
            status="Accepted",
            replayed=False,
        )

    except Exception:
        session.rollback()
        raise

def execute_single_card_replace_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
    position: int,
)->SingleCardReplaceCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = single_card_replace_command(
            session,
            user,
            game_session_id,
            request_id,
            position
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def multi_card_replace_command(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    request_id: UUID,
    positions: list[int],
)->MultiCardReplaceCommandOutcome:
    try:
        payload = normalize_command_payload(
            "MultiCardReplace",
            {"positions": positions}
        )
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()

        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "MultiCardReplace",
            payload
        )

        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "MultiCardReplace",
                payload
            ):
                outcome = MultiCardReplaceCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = MultiCardReplaceCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = MultiCardReplaceCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason"),
                )

            session.commit()
            return outcome

        try:
            resulting_turn = game.apply_multi_card_replace(
                session,
                user_account,
                game_session_id,
                positions
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return MultiCardReplaceCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        if resulting_turn.state == "Completed":
            game_round = game_context.get_active_round(
                session,
                game_session_id
            )
            if game_round is None:
                raise exceptions.InvalidGameStateException()

            game_turn.advance_turn_after_completion(
                session,
                game_session,
                game_round,
                resulting_turn
            )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        return MultiCardReplaceCommandOutcome(
            status="Accepted",
            replayed=False,
        )

    except Exception:
        session.rollback()
        raise

def execute_multi_card_replace_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
    positions: list[int],
)->MultiCardReplaceCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = multi_card_replace_command(
            session,
            user,
            game_session_id,
            request_id,
            positions
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def complete_replace_placement_command(
    session: Session,
    user_account: UserAccount,
    game_session_id: UUID,
    request_id: UUID,
    decision_token: UUID,
    choice: dict,
)->CompleteReplacePlacementCommandOutcome:
    try:
        payload = normalize_command_payload(
            "CompleteReplacePlacement",
            {
                "decision_token": decision_token,
                "choice": choice,
            }
        )
        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )

        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()

        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "CompleteReplacePlacement",
            payload
        )

        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "CompleteReplacePlacement",
                payload
            ):
                outcome = CompleteReplacePlacementCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = CompleteReplacePlacementCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = CompleteReplacePlacementCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason"),
                )

            session.commit()
            return outcome

        try:
            resulting_turn = game.apply_complete_replace_placement(
                session,
                user_account,
                game_session_id,
                decision_token,
                choice
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return CompleteReplacePlacementCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        if resulting_turn.state == "Completed":
            game_round = game_context.get_active_round(
                session,
                game_session_id
            )
            if game_round is None:
                raise exceptions.InvalidGameStateException()

            game_turn.advance_turn_after_completion(
                session,
                game_session,
                game_round,
                resulting_turn
            )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        return CompleteReplacePlacementCommandOutcome(
            status="Accepted",
            replayed=False,
        )

    except Exception:
        session.rollback()
        raise

def execute_complete_replace_placement_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
    decision_token: UUID,
    choice: dict,
)->CompleteReplacePlacementCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = complete_replace_placement_command(
            session,
            user,
            game_session_id,
            request_id,
            decision_token,
            choice
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def discard_draw_pile_card_with_ability_command(
    session: Session,
    game_session_id: UUID,
    user_account: UserAccount,
    request_id: UUID,
    ability: str,
)->DiscardDrawPileCardWithAbilityCommandOutcome:
    try:
        payload = normalize_command_payload(
            "DiscardDrawPileCardWithAbility",
            {"ability": ability}
        )

        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )
        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()

        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "DiscardDrawPileCardWithAbility",
            payload
        )
        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "DiscardDrawPileCardWithAbility",
                payload
            ):
                outcome = DiscardDrawPileCardWithAbilityCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = DiscardDrawPileCardWithAbilityCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = DiscardDrawPileCardWithAbilityCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason")
                )

            session.commit()
            return outcome

        try:
            game.apply_discard_draw_pile_card_with_ability(
                session,
                user_account,
                game_session_id,
                ability
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return DiscardDrawPileCardWithAbilityCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        return DiscardDrawPileCardWithAbilityCommandOutcome(
            status="Accepted",
            replayed=False
        )

    except Exception:
        session.rollback()
        raise

def execute_discard_draw_pile_card_with_ability_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
    ability: str,
)->DiscardDrawPileCardWithAbilityCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = discard_draw_pile_card_with_ability_command(
            session,
            game_session_id,
            user,
            request_id,
            ability
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def confirm_ability_target_command(
    session: Session,
    game_session_id: UUID,
    user_account: UserAccount,
    request_id: UUID,
    decision_token: UUID,
    target: dict,
)->ConfirmAbilityTargetCommandOutcome:
    try:
        payload = normalize_command_payload(
            "ConfirmAbilityTarget",
            {
                "decision_token": decision_token,
                "target": target,
            }
        )

        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )
        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()

        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "ConfirmAbilityTarget",
            payload
        )
        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "ConfirmAbilityTarget",
                payload
            ):
                outcome = ConfirmAbilityTargetCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = ConfirmAbilityTargetCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = ConfirmAbilityTargetCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason")
                )

            session.commit()
            return outcome

        try:
            resulting_turn = game.apply_confirm_ability_target(
                session,
                user_account,
                game_session_id,
                decision_token,
                target
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return ConfirmAbilityTargetCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        if resulting_turn.state == "Completed":
            game_round = game_context.get_active_round(
                session,
                game_session_id
            )
            if game_round is None:
                raise exceptions.InvalidGameStateException()

            game_turn.advance_turn_after_completion(
                session,
                game_session,
                game_round,
                resulting_turn
            )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        # The swap has committed, so both endpoints are now public facts
        # (player-views.md §4); the router turns this into a one-shot
        # "game.swapped" notice for every member of the game.
        swap_executed = None
        if target.get("kind") == "SwapTargets":
            swap_executed = SwapExecutedView(
                actor_account_id=user_account.id,
                own_position=int(target.get("own_position")),
                other_owner_account_id=UUID(
                    str(target.get("other_owner_account_id"))
                ),
                other_position=int(target.get("other_position"))
            )

        return ConfirmAbilityTargetCommandOutcome(
            status="Accepted",
            replayed=False,
            swap=swap_executed
        )

    except Exception:
        session.rollback()
        raise

def execute_confirm_ability_target_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
    decision_token: UUID,
    target: dict,
)->ConfirmAbilityTargetCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = confirm_ability_target_command(
            session,
            game_session_id,
            user,
            request_id,
            decision_token,
            target
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def end_ability_command(
    session: Session,
    game_session_id: UUID,
    user_account: UserAccount,
    request_id: UUID,
    decision_token: UUID,
)->EndAbilityCommandOutcome:
    try:
        payload = normalize_command_payload(
            "EndAbility",
            {"decision_token": decision_token}
        )

        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )
        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()

        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "EndAbility",
            payload
        )
        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "EndAbility",
                payload
            ):
                outcome = EndAbilityCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = EndAbilityCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = EndAbilityCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason")
                )

            session.commit()
            return outcome

        try:
            resulting_turn = game.apply_end_ability(
                session,
                user_account,
                game_session_id,
                decision_token
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return EndAbilityCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        game_round = game_context.get_active_round(
            session,
            game_session_id
        )
        if game_round is None:
            raise exceptions.InvalidGameStateException()

        game_turn.advance_turn_after_completion(
            session,
            game_session,
            game_round,
            resulting_turn
        )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        return EndAbilityCommandOutcome(
            status="Accepted",
            replayed=False
        )

    except Exception:
        session.rollback()
        raise

def execute_end_ability_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
    decision_token: UUID,
)->EndAbilityCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = end_ability_command(
            session,
            game_session_id,
            user,
            request_id,
            decision_token
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )

def undo_ability_discard_command(
    session: Session,
    game_session_id: UUID,
    user_account: UserAccount,
    request_id: UUID,
    decision_token: UUID,
)->UndoAbilityDiscardCommandOutcome:
    try:
        payload = normalize_command_payload(
            "UndoAbilityDiscard",
            {"decision_token": decision_token}
        )

        game_session = game_context.get_locked_game_session(
            session,
            game_session_id
        )
        game_player = session.execute(
            select(GamePlayer).where(
                GamePlayer.game_session_id == game_session_id,
                GamePlayer.account_id == user_account.id
            )
        ).scalar_one_or_none()

        if game_session is None or game_player is None:
            raise exceptions.GameNotAccessibleException()

        lookup = create_pending_command_request(
            session,
            game_session_id,
            user_account.id,
            request_id,
            "UndoAbilityDiscard",
            payload
        )
        request = lookup.request

        if not lookup.created:
            if not is_same_command_request(
                request,
                "UndoAbilityDiscard",
                payload
            ):
                outcome = UndoAbilityDiscardCommandOutcome(
                    status="IdentityConflict",
                    replayed=True
                )
            elif request.status == "Pending":
                outcome = UndoAbilityDiscardCommandOutcome(
                    status="NotYetDetermined",
                    replayed=True
                )
            else:
                outcome = UndoAbilityDiscardCommandOutcome(
                    status=request.status,
                    replayed=True,
                    reason=(
                        request.result_payload or {}
                    ).get("reason")
                )

            session.commit()
            return outcome

        try:
            game.apply_undo_ability_discard(
                session,
                user_account,
                game_session_id,
                decision_token
            )
        except tuple(BUSINESS_REJECTIONS) as exc:
            reason = BUSINESS_REJECTIONS[type(exc)]
            request.status = "Rejected"
            request.decided_at = datetime.now(timezone.utc)
            request.result_payload = {"reason": reason}

            session.commit()
            return UndoAbilityDiscardCommandOutcome(
                status="Rejected",
                replayed=False,
                reason=reason
            )

        request.status = "Accepted"
        request.decided_at = datetime.now(timezone.utc)
        request.result_payload = {}
        session.commit()

        return UndoAbilityDiscardCommandOutcome(
            status="Accepted",
            replayed=False
        )

    except Exception:
        session.rollback()
        raise

def execute_undo_ability_discard_command(
    token: str,
    game_session_id: UUID,
    request_id: UUID,
    decision_token: UUID,
)->UndoAbilityDiscardCommandOutcome:
    with Session(engine) as session:
        user = auth.get_authenticated_account(
            session,
            token
        )

        outcome = undo_ability_discard_command(
            session,
            game_session_id,
            user,
            request_id,
            decision_token
        )
        return _attach_state_revision(
            session,
            game_session_id,
            outcome
        )
