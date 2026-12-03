from fastapi import APIRouter, status, Request
from uuid import UUID
from starlette.concurrency import run_in_threadpool

from app.schemas import (InitialPeekCommandOutcome, InitialPeekCommandRequest,
                         GameView, InitialPeekPrivateView, InitialPeekCompleteCommandOutcome,
                         InitialPeekCompleteCommandRequest,
                         ReadyForNextRoundCommandOutcome,
                         ReadyForNextRoundCommandRequest,
                         DrawPilePrivateViewCommandOutCome,
                         DrawPilePrivateViewCommandRequest, DrawPilePrivateView,
                         TakeFromDiscardPileCommandRequest, TakeFromDiscardPileCommandOutcome,
                         CallCaboCommandRequest, CallCaboCommandOutcome,
                         SingleCardReplaceCommandRequest, SingleCardReplaceCommandOutcome,
                         DiscardDrawPileCardCommandRequest, DiscardDrawPileCardCommandOutcome,
                         MultiCardReplaceCommandRequest, MultiCardReplaceCommandOutcome,
                         CompleteReplacePlacementCommandRequest,
                         CompleteReplacePlacementCommandOutcome,
                         DiscardDrawPileCardWithAbilityCommandRequest,
                         DiscardDrawPileCardWithAbilityCommandOutcome,
                         ConfirmAbilityTargetCommandRequest,
                         ConfirmAbilityTargetCommandOutcome,
                         EndAbilityCommandRequest,
                         EndAbilityCommandOutcome,
                         UndoAbilityDiscardCommandRequest,
                         UndoAbilityDiscardCommandOutcome,
                         GameResultView,
                         DecisionContextView, AbilityRevealView,)
from app.depencicies import OriginCheckDep, SessionDep, ActiveUserDep
from app.services import game_command, game
from app.websocket.notification import (notification_game_changed,
                                        notification_game_swapped)
from app.exc import exceptions

router = APIRouter(
    prefix="/games",
    tags=["games"]
)

@router.post(
    "/{game_session_id}/commands/initial-peek",
    status_code=status.HTTP_200_OK,
    response_model=InitialPeekCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def initial_peek_command(
    request: Request,
    game_session_id: UUID,
    body: InitialPeekCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_initial_peek_command,
        token,
        game_session_id,
        body.request_id,
        body.position
    )
    
    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.get(
    "/{game_session_id}",
    status_code=status.HTTP_200_OK,
    response_model=GameView
)
def get_game_view(
    session: SessionDep,
    user: ActiveUserDep,
    game_session_id: UUID,
):
    return game.get_game_view(
        session,
        user,
        game_session_id
    )

@router.get(
    "/{game_session_id}/result",
    status_code=status.HTTP_200_OK,
    response_model=GameResultView
)
def get_game_result(
    session: SessionDep,
    user: ActiveUserDep,
    game_session_id: UUID,
):
    return game.get_game_result(
        session,
        user,
        game_session_id
    )

@router.get(
    "/{game_session_id}/initial-peek-view",
    status_code=status.HTTP_200_OK,
    response_model=InitialPeekPrivateView
)
def get_initial_peek_view(
    session: SessionDep,
    user: ActiveUserDep,
    game_session_id: UUID,
):
    return game.get_initial_peek_view(
        session,
        user,
        game_session_id
    )

@router.get(
    "/{game_session_id}/current-action-private-view",
    status_code=status.HTTP_200_OK,
    response_model=DrawPilePrivateView
)
def get_current_action_private_view(
    session: SessionDep,
    user: ActiveUserDep,
    game_session_id: UUID,
):
    return game.get_current_action_private_view(
        session,
        user,
        game_session_id
    )

@router.get(
    "/{game_session_id}/decision-context",
    status_code=status.HTTP_200_OK,
    response_model=DecisionContextView
)
def get_decision_context(
    session: SessionDep,
    user: ActiveUserDep,
    game_session_id: UUID,
):
    return game.get_decision_context(
        session,
        user,
        game_session_id
    )

@router.get(
    "/{game_session_id}/ability-reveal",
    status_code=status.HTTP_200_OK,
    response_model=AbilityRevealView
)
def get_ability_reveal(
    session: SessionDep,
    user: ActiveUserDep,
    game_session_id: UUID,
):
    return game.get_ability_reveal(
        session,
        user,
        game_session_id
    )

@router.post(
    "/{game_session_id}/commands/complete-initial-peek",
    status_code=status.HTTP_200_OK,
    response_model=InitialPeekCompleteCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def complete_initial_peek_command(
    request: Request,
    game_session_id: UUID,
    body: InitialPeekCompleteCommandRequest
):  
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_complete_initial_peek_command,
        token,
        game_session_id,
        body.request_id
    )
    
    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/ready-for-next-round",
    status_code=status.HTTP_200_OK,
    response_model=ReadyForNextRoundCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def ready_for_next_round_command(
    request: Request,
    game_session_id: UUID,
    body: ReadyForNextRoundCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_ready_for_next_round_command,
        token,
        game_session_id,
        body.request_id
    )

    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/single-card-replace",
    status_code=status.HTTP_200_OK,
    response_model=SingleCardReplaceCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def single_card_replace_command(
    request: Request,
    game_session_id: UUID,
    body: SingleCardReplaceCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_single_card_replace_command,
        token,
        game_session_id,
        body.request_id,
        body.position
    )

    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/multi-card-replace",
    status_code=status.HTTP_200_OK,
    response_model=MultiCardReplaceCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def multi_card_replace_command(
    request: Request,
    game_session_id: UUID,
    body: MultiCardReplaceCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_multi_card_replace_command,
        token,
        game_session_id,
        body.request_id,
        body.positions
    )

    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/complete-replace-placement",
    status_code=status.HTTP_200_OK,
    response_model=CompleteReplacePlacementCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def complete_replace_placement_command(
    request: Request,
    game_session_id: UUID,
    body: CompleteReplacePlacementCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_complete_replace_placement_command,
        token,
        game_session_id,
        body.request_id,
        body.decision_token,
        body.choice.model_dump(mode="json")
    )

    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/discard-drawpile-card",
    status_code=status.HTTP_200_OK,
    response_model=DiscardDrawPileCardCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def discard_draw_pile_card_command(
    request: Request,
    game_session_id: UUID,
    body: DiscardDrawPileCardCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_discard_draw_pile_card_command,
        token,
        game_session_id,
        body.request_id
    )

    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/call-cabo",
    status_code=status.HTTP_200_OK,
    response_model=CallCaboCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def call_cabo_command(
    request: Request,
    game_session_id: UUID,
    body: CallCaboCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_call_cabo_command,
        token,
        game_session_id,
        body.request_id
    )

    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/draw-from-drawpile",
    status_code=status.HTTP_200_OK,
    response_model=DrawPilePrivateViewCommandOutCome,
    dependencies=[OriginCheckDep]
)
async def draw_from_drawpile_command(
    request: Request,
    game_session_id: UUID,
    body: DrawPilePrivateViewCommandRequest
):  
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_draw_from_drawpile_command,
        token,
        game_session_id,
        body.request_id
    )
    
    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/discard-drawpile-card-with-ability",
    status_code=status.HTTP_200_OK,
    response_model=DiscardDrawPileCardWithAbilityCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def discard_draw_pile_card_with_ability_command(
    request: Request,
    game_session_id: UUID,
    body: DiscardDrawPileCardWithAbilityCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_discard_draw_pile_card_with_ability_command,
        token,
        game_session_id,
        body.request_id,
        body.ability
    )

    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/confirm-ability-target",
    status_code=status.HTTP_200_OK,
    response_model=ConfirmAbilityTargetCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def confirm_ability_target_command(
    request: Request,
    game_session_id: UUID,
    body: ConfirmAbilityTargetCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_confirm_ability_target_command,
        token,
        game_session_id,
        body.request_id,
        body.decision_token,
        body.target.model_dump(mode="json")
    )

    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )
        if outcome.swap is not None:
            await notification_game_swapped(
                game_session_id,
                outcome.state_revision,
                outcome.swap.actor_account_id,
                outcome.swap.own_position,
                outcome.swap.other_owner_account_id,
                outcome.swap.other_position
            )

    return outcome

@router.post(
    "/{game_session_id}/commands/end-ability",
    status_code=status.HTTP_200_OK,
    response_model=EndAbilityCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def end_ability_command(
    request: Request,
    game_session_id: UUID,
    body: EndAbilityCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_end_ability_command,
        token,
        game_session_id,
        body.request_id,
        body.decision_token
    )

    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/undo-ability-discard",
    status_code=status.HTTP_200_OK,
    response_model=UndoAbilityDiscardCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def undo_ability_discard_command(
    request: Request,
    game_session_id: UUID,
    body: UndoAbilityDiscardCommandRequest
):
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_undo_ability_discard_command,
        token,
        game_session_id,
        body.request_id,
        body.decision_token
    )

    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome

@router.post(
    "/{game_session_id}/commands/take-from-discardpile",
    status_code=status.HTTP_200_OK,
    response_model=TakeFromDiscardPileCommandOutcome,
    dependencies=[OriginCheckDep]
)
async def take_from_discardpile_command(
    request: Request,
    game_session_id: UUID,
    body: TakeFromDiscardPileCommandRequest
):  
    token = request.cookies.get("hub_session_token")
    if not token:
        raise exceptions.InvalidCookieException()

    outcome = await run_in_threadpool(
        game_command.execute_take_from_discardpile_command,
        token,
        game_session_id,
        body.request_id
    )
    
    if outcome.status == "Accepted" and not outcome.replayed:
        await notification_game_changed(
            game_session_id,
            outcome.state_revision
        )

    return outcome