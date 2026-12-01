import uuid
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import (ForeignKey, String, func, DateTime, Integer,
                        CheckConstraint, Index, text,
                        UniqueConstraint, Boolean)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from datetime import datetime
from typing import Any

from app.database import Base


class GameSession(Base):
    __tablename__ = "game_sessions"
    __table_args__ = (
        CheckConstraint(
            "state IN ('Starting', 'Playing', 'Completed', 'Aborted')",
            name="ck_game_sessions_state"
        ),
        Index(
            "uq_game_sessions_room_id",
            "room_id",
            unique=True,
            postgresql_where=text("state IN ('Starting', 'Playing')")
        ),
        CheckConstraint(
            "state_revision >= 0",
            name="ck_game_sessions_state_revision_nonnegative"
        )
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        primary_key=True
    )

    room_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rooms.id"),
        nullable=False
    )

    state: Mapped[str] = mapped_column(
        String(20),
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    state_revision: Mapped[int] = mapped_column(
        server_default=text("0"),
        nullable=False,
    )

class GamePlayer(Base):
    __tablename__ = "game_players"
    __table_args__ = (
        CheckConstraint(
            "seat_index >= 0 AND seat_index <= 3",
            name="ck_game_players_seat_index_inrange"
        ),
        UniqueConstraint(
            "game_session_id",
            "account_id",
            name="uq_game_players_game_session_id_account_id"
        ),
        UniqueConstraint(
            "game_session_id",
            "seat_index",
            name="uq_game_players_game_session_id_seat_index"
        ),
        CheckConstraint(
            "initial_peek_1st_card_id IS NOT NULL "
            "OR initial_peek_2nd_card_id IS NULL",
            name="ck_game_players_peek_card_valid"
        ),
        CheckConstraint(
            "initial_peek_1st_card_id <> initial_peek_2nd_card_id",
            name="ck_game_players_peek_distinct"
        ),
        CheckConstraint(
            "game_total >= 0",
            name="ck_game_players_game_total_nonnegative"
        )
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        primary_key=True
    )

    game_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_sessions.id"),
        nullable=False
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user_accounts.id"),
        nullable=False
    )

    seat_index: Mapped[int] = mapped_column(
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    initial_peek_completed: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default=text("false")
    )

    initial_peek_1st_card_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "game_cards.id",
            name="fk_game_players_initial_peek_1st_card_id",
            use_alter=True
        ),
        nullable=True
    )

    initial_peek_2nd_card_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "game_cards.id",
            name="fk_game_players_initial_peek_2nd_card_id",
            use_alter=True
        ),
        nullable=True
    )

    game_total: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0")
    )

    score_reset_used: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false")
    )

    next_round_ready: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false")
    )

class GameRound(Base):
    __tablename__ = "game_rounds"
    __table_args__ = (
        CheckConstraint(
            "round_number >= 1",
            name="ck_game_rounds_round_number_positive"
        ),
        UniqueConstraint(
            "game_session_id",
            "round_number",
            name="uq_game_rounds_game_session_id_round_number"
        ),
        CheckConstraint(
            "state IN ('RoundIntermission', 'InitialReveal', 'Playing', "
            "'FinalTurns', 'Settling', 'Completed', 'Aborted')",
            name="ck_game_rounds_state_inrange"
        ),
        CheckConstraint(
            "(state IN ('RoundIntermission', 'InitialReveal', 'Playing', "
            "'FinalTurns', 'Settling') "
            "AND ended_at IS NULL) OR "
            "(state IN ('Completed', 'Aborted') AND ended_at IS NOT NULL)",
            name="ck_game_rounds_state_valid"
        ),
        CheckConstraint(
            "(state = 'RoundIntermission' AND ready_deadline_at IS NOT NULL) "
            "OR (state <> 'RoundIntermission' AND ready_deadline_at IS NULL)",
            name="ck_game_rounds_ready_deadline_valid"
        ),
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at",
            name="ck_game_rounds_timestamp_valid"
        ),
        CheckConstraint(
            "state IN ('InitialReveal', 'Aborted') "
            "OR starting_game_player_id IS NOT NULL",
            name="ck_game_rounds_starting_player_valid"
        ),
        CheckConstraint(
            "state <> 'FinalTurns' OR cabo_caller_game_player_id IS NOT NULL",
            name="ck_game_rounds_final_turns_caller_valid"
        ),
        Index(
            "uq_game_rounds_active_game_session_id",
            "game_session_id",
            unique=True,
            postgresql_where=text(
                "state IN ('RoundIntermission', 'InitialReveal', 'Playing', "
                "'FinalTurns', 'Settling')"
            )
        )
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        primary_key=True
    )

    game_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_sessions.id"),
        nullable=False
    )

    round_number: Mapped[int] = mapped_column(
        nullable=False
    )

    state: Mapped[str] = mapped_column(
        String(20),
        nullable=False
    )

    starting_game_player_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("game_players.id"),
        nullable=True
    )

    cabo_caller_game_player_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("game_players.id"),
        nullable=True
    )

    initial_peek_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    ready_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )

    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

class GameCard(Base):
    __tablename__="game_cards"
    __table_args__=(
        CheckConstraint(
            "value >=0 AND value <= 13",
            name="ck_game_cards_value_inrange"
        ),
        CheckConstraint(
            "location IN ('DrawPile', 'PendingAction', 'DiscardPile', 'Hand')",
            name="ck_game_cards_location_valid"
        ),
        CheckConstraint(
            "position >= 0",
            name="ck_game_cards_position_nonnegative"
        ),
        CheckConstraint(
            """
            (location = 'Hand' AND owner_game_player_id IS NOT NULL)
            OR
            (location <> 'Hand' AND owner_game_player_id IS NULL)
            """,
            name="ck_game_cards_owner_game_player_id_valid"
        ),
        CheckConstraint(
            "(location = 'DiscardPile' AND face_up = TRUE) OR " \
            "(location = 'DrawPile' AND face_up = FALSE) OR " \
            "(location IN ('PendingAction', 'Hand'))",
            name="ck_game_cards_face_up_valid"
        )
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        primary_key=True
    )

    game_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_sessions.id"),
        nullable=False
    )

    game_round_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_rounds.id"),
        nullable=False
    )

    value: Mapped[int] = mapped_column(
        nullable=False
    )

    location: Mapped[str] = mapped_column(
        String(20),
        nullable=False
    )

    owner_game_player_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("game_players.id"),
        nullable=True
    )

    position: Mapped[int] = mapped_column(
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    face_up: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False
    )

class GameTurn(Base):
    __tablename__ = "game_turns"
    __table_args__ = (
        CheckConstraint(
            "turn_number >= 1",
            name="ck_game_turns_turn_number_positive"
        ),
        UniqueConstraint(
            "game_session_id",
            "turn_number",
            name="uq_game_turns_turn_number_in_game_session"
        ),
        CheckConstraint(
            "state IN ('AwaitingAction', 'AwaitingCardDecision', "
            "'AwaitingPlacement', 'AwaitingAbilityTarget', "
            "'AwaitingRevealConfirmation', 'Completed', 'Aborted')",
            name="ck_game_turns_state_inrange"
        ),
        CheckConstraint(
            "(state IN ('AwaitingAction', 'AwaitingCardDecision', "
            "'AwaitingPlacement', 'AwaitingAbilityTarget', "
            "'AwaitingRevealConfirmation') AND ended_at IS NULL) "
            "OR "
            "(state IN ('Completed', 'Aborted') AND ended_at IS NOT NULL)",
            name="ck_game_turns_state_valid"
        ),
        CheckConstraint(
            "(started_at < deadline_at) AND (ended_at IS NULL OR ended_at >= started_at)",
            name="ck_game_turns_timestamp_valid"
        ),
        Index(
            "uq_game_turns_game_session_id",
            "game_session_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL")
        ),
        CheckConstraint(
            "main_card_source IS NULL OR " \
            "main_card_source IN ('DrawPile', 'DiscardPile')",
            name="ck_game_turns_main_card_source_valid"
        ),
        CheckConstraint(
            "(state = 'AwaitingAction' AND " \
            "main_card_id IS NULL AND " \
            "main_card_source IS NULL) OR " \
            "(state <> 'AwaitingAction')",
            name="ck_game_turns_main_card_info_null_in_awaitingaction"
        ),
        CheckConstraint(
            "(state IN ('AwaitingCardDecision', 'AwaitingPlacement') AND " \
            "main_card_id IS NOT NULL AND " \
            "main_card_source IS NOT NULL) OR " \
            "(state NOT IN ('AwaitingCardDecision', 'AwaitingPlacement'))",
            name="ck_game_turns_main_card_info_notnull_in_awaitingcarddecision"
        ),
        CheckConstraint(
            "extra_penalty_points >= 0",
            name="ck_game_turns_extra_penalty_points_nonnegative"
        )
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        primary_key=True,
    )

    game_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_sessions.id"),
        nullable=False
    )

    game_round_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_rounds.id"),
        nullable=False
    )

    game_player_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_players.id"),
        nullable=False
    )

    turn_number: Mapped[int] = mapped_column(
        nullable=False
    )

    state: Mapped[str] = mapped_column(
        String(30),
        nullable=False
    )

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )

    deadline_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    main_card_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "game_cards.id",
            name="fk_game_turns_main_card_id"),
        nullable=True
    )

    main_card_source: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True
    )

    extra_penalty_points: Mapped[int] = mapped_column(
        default=0,
        server_default=text("0"),
        nullable=False
    )

    is_final_turn: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false")
    )

class GameRoundResult(Base):
    __tablename__ = "game_round_results"
    __table_args__ = (
        UniqueConstraint(
            "game_round_id",
            "game_player_id",
            name="uq_game_round_results_round_player"
        ),
        CheckConstraint(
            "hand_sum >= 0",
            name="ck_game_round_results_hand_sum_nonnegative"
        ),
        CheckConstraint(
            "round_score >= 0",
            name="ck_game_round_results_round_score_nonnegative"
        ),
        CheckConstraint(
            "extra_penalty_points >= 0",
            name="ck_game_round_results_extra_penalty_nonnegative"
        ),
        CheckConstraint(
            "game_total_after >= 0",
            name="ck_game_round_results_game_total_nonnegative"
        ),
        CheckConstraint(
            "cabo_success IS NULL OR is_cabo_caller",
            name="ck_game_round_results_cabo_caller_valid"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        primary_key=True
    )

    game_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_sessions.id"),
        nullable=False
    )

    game_round_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_rounds.id"),
        nullable=False
    )

    game_player_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_players.id"),
        nullable=False
    )

    hand_sum: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    round_score: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    extra_penalty_points: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0")
    )

    is_cabo_caller: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false")
    )

    cabo_success: Mapped[bool | None] = mapped_column(
        Boolean,
        nullable=True
    )

    is_kamikaze: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false")
    )

    game_total_after: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    reset_applied: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false")
    )

    final_hand_values: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

class GameTurnReplace(Base):
    __tablename__ = "game_turn_replaces"
    __table_args__ = (
        UniqueConstraint(
            "game_turn_id",
            name="uq_game_turn_replaces_game_turn_id"
        ),
        CheckConstraint(
            "outcome IN ('Success', 'Mismatch')",
            name="ck_game_turn_replaces_outcome_valid"
        ),
        CheckConstraint(
            "jsonb_array_length(selected_card_ids) >= 2 AND " \
            "jsonb_array_length(selected_card_ids) <= 4",
            name="ck_game_turn_replaces_selected_count"
        ),
        CheckConstraint(
            "new_card_position IS NULL OR new_card_position >= 0",
            name="ck_game_turn_replaces_new_position_nonnegative"
        ),
        CheckConstraint(
            "main_card_side IS NULL OR main_card_side IN ('Left', 'Right')",
            name="ck_game_turn_replaces_main_side_valid"
        ),
        CheckConstraint(
            "penalty_card_side IS NULL OR " \
            "penalty_card_side IN ('Left', 'Right')",
            name="ck_game_turn_replaces_penalty_side_valid"
        ),
        CheckConstraint(
            "penalty_card_id IS NULL OR penalty_card_id <> main_card_id",
            name="ck_game_turn_replaces_penalty_distinct"
        )
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        primary_key=True
    )

    game_turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_turns.id"),
        nullable=False
    )

    game_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_sessions.id"),
        nullable=False
    )

    game_round_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_rounds.id"),
        nullable=False
    )

    main_card_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_cards.id"),
        nullable=False
    )

    penalty_card_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("game_cards.id"),
        nullable=True
    )

    selected_card_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False
    )

    outcome: Mapped[str] = mapped_column(
        String(20),
        nullable=False
    )

    new_card_position: Mapped[int | None] = mapped_column(
        nullable=True
    )

    main_card_side: Mapped[str | None] = mapped_column(
        String(10),
        nullable=True
    )

    penalty_card_side: Mapped[str | None] = mapped_column(
        String(10),
        nullable=True
    )

    decision_token: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        nullable=False
    )

    committed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

class GameTurnAbility(Base):
    __tablename__ = "game_turn_abilities"
    __table_args__ = (
        UniqueConstraint(
            "game_turn_id",
            "sequence",
            name="uq_game_turn_abilities_turn_sequence"
        ),
        UniqueConstraint(
            "decision_token",
            name="uq_game_turn_abilities_decision_token"
        ),
        Index(
            "uq_game_turn_abilities_active_game_turn_id",
            "game_turn_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL")
        ),
        Index(
            "uq_game_turn_abilities_undone_game_turn_id",
            "game_turn_id",
            unique=True,
            postgresql_where=text("undone_at IS NOT NULL")
        ),
        CheckConstraint(
            "sequence >= 1",
            name="ck_game_turn_abilities_sequence_positive"
        ),
        CheckConstraint(
            "ability_type IN ('Peek', 'Spy', 'Swap')",
            name="ck_game_turn_abilities_type_valid"
        ),
        CheckConstraint(
            "secondary_target_card_id IS NULL OR ability_type = 'Swap'",
            name="ck_game_turn_abilities_secondary_only_swap"
        ),
        CheckConstraint(
            "confirmed_at IS NULL OR target_card_id IS NOT NULL",
            name="ck_game_turn_abilities_confirmed_target_valid"
        ),
        CheckConstraint(
            "ability_type <> 'Swap' OR confirmed_at IS NULL "
            "OR secondary_target_card_id IS NOT NULL",
            name="ck_game_turn_abilities_swap_secondary_valid"
        ),
        CheckConstraint(
            "target_card_id IS NULL OR target_card_id <> source_card_id",
            name="ck_game_turn_abilities_target_distinct_from_source"
        ),
        CheckConstraint(
            "secondary_target_card_id IS NULL "
            "OR secondary_target_card_id <> source_card_id",
            name="ck_game_turn_abilities_secondary_distinct_from_source"
        ),
        CheckConstraint(
            "target_card_id IS NULL OR secondary_target_card_id IS NULL "
            "OR target_card_id <> secondary_target_card_id",
            name="ck_game_turn_abilities_targets_distinct"
        ),
        CheckConstraint(
            "undone_at IS NULL OR ("
            "ability_type IN ('Peek', 'Spy') AND "
            "confirmed_at IS NULL AND ended_at IS NOT NULL"
            ")",
            name="ck_game_turn_abilities_undo_valid"
        )
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        primary_key=True
    )

    game_turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_turns.id"),
        nullable=False
    )

    game_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_sessions.id"),
        nullable=False
    )

    game_round_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_rounds.id"),
        nullable=False
    )

    sequence: Mapped[int] = mapped_column(
        nullable=False
    )

    ability_type: Mapped[str] = mapped_column(
        String(10),
        nullable=False
    )

    source_card_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_cards.id"),
        nullable=False
    )

    decision_token: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        nullable=False
    )

    ability_deadline_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )

    target_card_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("game_cards.id"),
        nullable=True
    )

    secondary_target_card_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("game_cards.id"),
        nullable=True
    )

    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    undone_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

class GameCommandRequest(Base):
    __tablename__ = "game_command_requests"
    __table_args__ = (
        UniqueConstraint(
            "game_session_id",
            "account_id",
            "request_id",
            name="uq_game_command_requests_identity"
        ),
        CheckConstraint(
            "status IN ('Pending', 'Accepted', 'Rejected')",
            name="ck_game_command_requests_status"
        ),
        CheckConstraint(
            "(status = 'Pending' And decided_at IS NULL) OR "
            "(status IN ('Accepted', 'Rejected') AND decided_at IS NOT NULL)",
            name="ck_game_command_requests_decided_at"
        )
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    game_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("game_sessions.id"),
        nullable=False
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user_accounts.id"),
        nullable=False
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False
    )

    command_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="Pending"
    )

    request_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )

    result_payload: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )