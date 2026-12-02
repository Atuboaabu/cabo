from typing import Literal, Self, Annotated
from uuid import UUID
from datetime import datetime
from pydantic import BaseModel, Field, model_validator

class GameStartResponse(BaseModel):
    id: UUID
    room_id: UUID
    state: str
    started_at: datetime

class InitialPeekResult(BaseModel):
    position: int
    value: int
    remaining_peek_count: int
    deadline_at: datetime

class InitialPeekCompleteResult(BaseModel):
    all_players_completed: bool

class InitialPeekTimeoutResult(BaseModel):
    status: Literal["Transitioned", "NotDue", "NotApplicable"]

class ReadyForNextRoundResult(BaseModel):
    all_players_ready: bool

class RoundIntermissionTimeoutResult(BaseModel):
    status: Literal["Transitioned", "NotDue", "NotApplicable"]

class FaceDownCardView(BaseModel):
    position: int = Field(ge=0)
    face_up: Literal[False] = False

class FaceUpCardView(BaseModel):
    position: int = Field(ge=0)
    face_up: Literal[True] = True
    value: int = Field(ge=0, le=13)

CardView = FaceDownCardView | FaceUpCardView

class GamePlayerView(BaseModel):
    account_id: UUID
    username: str
    seat_index: Annotated[int, Field(ge=0, le=3)]
    hand_cards: list[CardView]
    initial_peek_completed: bool
    initial_peek_confirmed_positions: list[
        Annotated[int, Field(ge=0, le=3)]
    ] = Field(max_length=2)
    next_round_ready: bool

class DrawPileView(BaseModel):
    card_count: int = Field(ge=0)

class DiscardPileView(BaseModel):
    card_count: int = Field(ge=0)
    top_card_value: Annotated[int, Field(ge=0, le=13)] | None

    @model_validator(mode="after")
    def validate_pile_state(self)->Self:
        if self.card_count == 0 and self.top_card_value is not None:
            raise ValueError(
                "Empty discard pile must have no top card"
            )
        
        if self.card_count != 0 and self.top_card_value is None:
            raise ValueError(
                "No-Empty discard pile must have a top card"
            )
        
        return self

class ActiveTurnView(BaseModel):
    id: UUID
    turn_number: int = Field(gt=0)
    acting_account_id: UUID
    started_at: datetime
    deadline_at: datetime

class PublicAbilityView(BaseModel):
    ability_type: Literal["Peek", "Spy"]
    target_owner_account_id: UUID
    target_position: Annotated[int, Field(ge=0)]

class InitialPeekCardView(BaseModel):
    position: int = Field(ge=0, le=3)
    value: int = Field(ge=0, le=13)

class InitialPeekPrivateView(BaseModel):
    game_session_id: UUID
    account_id: UUID

    revealed_cards: list[InitialPeekCardView] = Field(
        max_length=2
    )

    remaining_peek_count: int = Field(ge=0, le=2)

    deadline_at: datetime
    server_time: datetime

class DrawPilePrivateView(BaseModel):
    value: int = Field(ge=0, le=13)

class TakeFromDiscardPileResult(BaseModel):
    value: int = Field(ge=0, le=13)

class DecisionTargetView(BaseModel):
    owner_account_id: UUID
    position: Annotated[int, Field(ge=0)]
    face_up: bool

class DrawPileMainCardDecisionView(BaseModel):
    source: Literal["DrawPile"] = "DrawPile"

class DiscardPileMainCardDecisionView(BaseModel):
    source: Literal["DiscardPile"] = "DiscardPile"
    value: int = Field(ge=0, le=13)

MainCardDecisionView = (
    DrawPileMainCardDecisionView | DiscardPileMainCardDecisionView
)

class ReplacePlacementView(BaseModel):
    decision_token: UUID
    task: Literal[
        "ChooseNewCardPosition",
        "ChooseMainCardSide",
        "ChoosePenaltyCardSide",
    ]
    candidate_positions: list[Annotated[int, Field(ge=0)]] = Field(
        default_factory=list
    )
    main_card_side: Literal["Left", "Right"] | None = None

class AbilityTargetContextView(BaseModel):
    decision_token: UUID
    ability_type: Literal["Peek", "Spy", "Swap"]
    ability_deadline_at: datetime
    peek_candidates: list[DecisionTargetView] = Field(default_factory=list)
    spy_candidates: list[DecisionTargetView] = Field(default_factory=list)
    swap_own_candidates: list[DecisionTargetView] = Field(default_factory=list)
    swap_other_candidates: list[DecisionTargetView] = Field(default_factory=list)

class AbilityRevealContextView(BaseModel):
    decision_token: UUID
    ability_type: Literal["Peek", "Spy"]
    target_owner_account_id: UUID
    target_position: Annotated[int, Field(ge=0)]
    ability_deadline_at: datetime

class DecisionContextView(BaseModel):
    game_session_id: UUID
    round_number: int = Field(ge=1)
    turn_id: UUID
    turn_number: int = Field(gt=0)
    account_id: UUID
    decision_type: Literal[
        "ChooseAction",
        "HandleMainCard",
        "HandleReplacePlacement",
        "ChooseAbilityTarget",
        "ObserveAbilityReveal",
    ]
    main_card: MainCardDecisionView | None
    legal_actions: list[Literal[
        "DrawFromDrawPile",
        "TakeFromDiscardPile",
        "CallCabo",
        "DiscardDrawPileCard",
        "SingleCardReplace",
        "MultiCardReplace",
        "ChooseNewCardPosition",
        "ChooseMainCardSide",
        "ChoosePenaltyCardSide",
        "UsePeek",
        "UseSpy",
        "UseSwap",
        "ConfirmPeekTarget",
        "ConfirmSpyTarget",
        "ConfirmSwapTargets",
        "EndAbility",
        "UndoAbilityDiscard",
    ]]
    replace_targets: list[DecisionTargetView]
    replace_placement: ReplacePlacementView | None = None
    ability_targets: AbilityTargetContextView | None = None
    ability_reveal: AbilityRevealContextView | None = None
    deadline_at: datetime
    server_time: datetime
    state_revision: int = Field(ge=0)
    schema_version: int = Field(default=1, ge=1)

class GameView(BaseModel):
    id: UUID
    room_id: UUID
    state: str
    phase: str
    viewer_account_id: UUID
    players: list[GamePlayerView]
    draw_pile: DrawPileView
    discard_pile: DiscardPileView
    active_turn: ActiveTurnView | None
    active_ability: PublicAbilityView | None = None
    cabo_caller_account_id: UUID | None = None
    final_turns_remaining_account_ids: list[UUID] = Field(
        default_factory=list
    )
    initial_peek_deadline_at: datetime | None
    ready_deadline_at: datetime | None = None
    server_time: datetime
    schema_version: int = Field(ge=1)
    state_revision: int = Field(ge=0)
    # Same shape and authorization as GET /decision-context; embedded only for
    # the acting viewer so a turn update needs no extra round trip.
    decision_context: DecisionContextView | None = None

class AbilityRevealView(BaseModel):
    game_session_id: UUID
    round_number: int = Field(ge=1)
    turn_id: UUID
    turn_number: int = Field(gt=0)
    account_id: UUID
    ability_type: Literal["Peek", "Spy"]
    target_owner_account_id: UUID
    target_position: Annotated[int, Field(ge=0)]
    value: int = Field(ge=0, le=13)
    reveal_deadline_at: datetime
    server_time: datetime
    state_revision: int = Field(ge=0)

class GameTurnTimeoutResult(BaseModel):
    status: Literal["Transitioned", "NotDue", "NotApplicable"]

class RoundResultCardView(BaseModel):
    position: Annotated[int, Field(ge=0)]
    value: Annotated[int, Field(ge=0, le=13)]

class PlayerRoundResultView(BaseModel):
    account_id: UUID
    username: str
    seat_index: Annotated[int, Field(ge=0, le=3)]
    final_hand_cards: list[RoundResultCardView]
    hand_sum: int = Field(ge=0)
    round_score: int = Field(ge=0)
    extra_penalty_points: int = Field(ge=0)
    is_cabo_caller: bool
    cabo_success: bool | None
    is_kamikaze: bool
    game_total_after: int = Field(ge=0)
    reset_applied: bool

class RoundResultView(BaseModel):
    game_session_id: UUID
    round_number: int = Field(ge=1)
    completed_at: datetime
    cabo_caller_account_id: UUID | None
    players: list[PlayerRoundResultView]

class RoundResultPlayerSummaryView(BaseModel):
    account_id: UUID
    seat_index: Annotated[int, Field(ge=0, le=3)]
    round_score: int = Field(ge=0)

class RoundResultSummaryView(BaseModel):
    round_number: int = Field(ge=1)
    completed_at: datetime
    cabo_caller_account_id: UUID | None
    players: list[RoundResultPlayerSummaryView]

class GamePlayerProgressView(BaseModel):
    account_id: UUID
    username: str
    seat_index: Annotated[int, Field(ge=0, le=3)]
    game_total: int = Field(ge=0)
    score_reset_used: bool

class GameResultView(BaseModel):
    game_session_id: UUID
    state: str
    completed_at: datetime | None
    active_round_number: int | None
    latest_completed_round: RoundResultView | None
    previous_rounds: list[RoundResultSummaryView]
    players: list[GamePlayerProgressView]
    winner_account_ids: list[UUID]
    server_time: datetime