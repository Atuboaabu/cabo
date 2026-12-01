from pydantic import BaseModel, Field, ConfigDict, model_validator
from typing import Annotated, Literal, Self
from uuid import UUID

from app.schemas.game import (InitialPeekResult, InitialPeekCompleteResult,
                              DrawPilePrivateView, TakeFromDiscardPileResult,
                              ReadyForNextRoundResult)

class InitialPeekCommandPayload(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    position: int = Field(ge=0, le=3)

class InitialPeekCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]

    replayed: bool
    reason: str | None = None
    peek_result: InitialPeekResult | None = None

class InitialPeekCommandRequest(BaseModel):
    request_id: UUID
    position: int = Field(ge=0, le=3)

class InitialPeekCompleteCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None
    complete_result: InitialPeekCompleteResult | None = None

class InitialPeekCompleteCommandRequest(BaseModel):
    request_id: UUID

class ReadyForNextRoundCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None
    ready_result: ReadyForNextRoundResult | None = None

class ReadyForNextRoundCommandRequest(BaseModel):
    request_id: UUID

class DrawPilePrivateViewCommandOutCome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None
    draw_pile_result: DrawPilePrivateView | None = None

class DrawPilePrivateViewCommandRequest(BaseModel):
    request_id: UUID

class TakeFromDiscardPileCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None
    discard_pile_result: TakeFromDiscardPileResult | None = None

class TakeFromDiscardPileCommandRequest(BaseModel):
    request_id: UUID

class CallCaboCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None

class CallCaboCommandRequest(BaseModel):
    request_id: UUID

class SingleCardReplaceCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None

class SingleCardReplaceCommandRequest(BaseModel):
    request_id: UUID
    position: int = Field(ge=0)

class SingleCardReplaceCommandPayload(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    position: int = Field(ge=0)

class DiscardDrawPileCardCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None

class DiscardDrawPileCardCommandRequest(BaseModel):
    request_id: UUID

class MultiCardReplaceCommandPayload(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    positions: list[Annotated[int, Field(ge=0)]] = Field(
        min_length=2,
        max_length=4
    )

    @model_validator(mode="after")
    def validate_distinct_positions(self)->Self:
        if len(set(self.positions)) != len(self.positions):
            raise ValueError("Replace target positions must be distinct")
        return self

class MultiCardReplaceCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None

class MultiCardReplaceCommandRequest(BaseModel):
    request_id: UUID
    positions: list[Annotated[int, Field(ge=0)]] = Field(
        min_length=2,
        max_length=4
    )

    @model_validator(mode="after")
    def validate_distinct_positions(self)->Self:
        if len(set(self.positions)) != len(self.positions):
            raise ValueError("Replace target positions must be distinct")
        return self

class NewCardPositionChoice(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    kind: Literal["NewCardPosition"] = "NewCardPosition"
    position: Annotated[int, Field(ge=0)]

class MainCardSideChoice(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    kind: Literal["MainCardSide"] = "MainCardSide"
    side: Literal["Left", "Right"]

class PenaltyCardSideChoice(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    kind: Literal["PenaltyCardSide"] = "PenaltyCardSide"
    side: Literal["Left", "Right"]

ReplacePlacementChoice = Annotated[
    NewCardPositionChoice | MainCardSideChoice | PenaltyCardSideChoice,
    Field(discriminator="kind")
]

class CompleteReplacePlacementCommandPayload(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    decision_token: UUID
    choice: ReplacePlacementChoice

class CompleteReplacePlacementCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None

class CompleteReplacePlacementCommandRequest(BaseModel):
    request_id: UUID
    decision_token: UUID
    choice: ReplacePlacementChoice

class DiscardDrawPileCardWithAbilityCommandPayload(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    ability: Literal["Peek", "Spy", "Swap"]

class DiscardDrawPileCardWithAbilityCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None

class DiscardDrawPileCardWithAbilityCommandRequest(BaseModel):
    request_id: UUID
    ability: Literal["Peek", "Spy", "Swap"]

class PeekAbilityTargetChoice(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    kind: Literal["PeekTarget"] = "PeekTarget"
    position: Annotated[int, Field(ge=0)]

class SpyAbilityTargetChoice(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    kind: Literal["SpyTarget"] = "SpyTarget"
    owner_account_id: Annotated[UUID, Field(strict=False)]
    position: Annotated[int, Field(ge=0)]

class SwapAbilityTargetChoice(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    kind: Literal["SwapTargets"] = "SwapTargets"
    own_position: Annotated[int, Field(ge=0)]
    other_owner_account_id: Annotated[UUID, Field(strict=False)]
    other_position: Annotated[int, Field(ge=0)]

AbilityTargetChoice = Annotated[
    PeekAbilityTargetChoice |
    SpyAbilityTargetChoice |
    SwapAbilityTargetChoice,
    Field(discriminator="kind")
]

class ConfirmAbilityTargetCommandPayload(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    decision_token: UUID
    target: AbilityTargetChoice

class ConfirmAbilityTargetCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None

class ConfirmAbilityTargetCommandRequest(BaseModel):
    request_id: UUID
    decision_token: UUID
    target: AbilityTargetChoice

class EndAbilityCommandPayload(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    decision_token: UUID

class EndAbilityCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None

class EndAbilityCommandRequest(BaseModel):
    request_id: UUID
    decision_token: UUID

class UndoAbilityDiscardCommandPayload(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid"
    )

    decision_token: UUID

class UndoAbilityDiscardCommandOutcome(BaseModel):
    status: Literal[
        "Accepted",
        "Rejected",
        "NotYetDetermined",
        "IdentityConflict"
    ]
    replayed: bool
    reason: str | None = None

class UndoAbilityDiscardCommandRequest(BaseModel):
    request_id: UUID
    decision_token: UUID