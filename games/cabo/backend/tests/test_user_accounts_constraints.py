from sqlalchemy import select, func, delete
from sqlalchemy.engine import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
import pytest
import uuid

from app.config import settings
from app.models import UserAccount

engine = create_engine(
    url = settings.test_database_url,
    echo = settings.sql_echo,
)

def _unique_suffix() -> str:
    return uuid.uuid4().hex[:10]

def test_user_accounts_unique_normalized_username():
    suffix = _unique_suffix()
    normalized = f"alice_{suffix}"
    account_id = None
    with Session(engine) as session:
        first = UserAccount(
            username = f"Alice_{suffix}",
            normalized_username = normalized,
            hub_user_id = uuid.uuid4(),
        )
        session.add(first)
        session.commit()
        session.refresh(first)
        account_id = first.id

        duplicate = UserAccount(
            username = f"alice_{suffix}",
            normalized_username = normalized,
            hub_user_id = uuid.uuid4(),
        )
        with pytest.raises(IntegrityError):
            session.add(duplicate)
            session.flush()
        session.rollback()

    with Session(engine) as session:
        row = session.execute(
            select(UserAccount).where(
                UserAccount.normalized_username == normalized
            )
        ).scalar_one_or_none()
        assert row is not None
        assert row.id == account_id
        session.execute(
            delete(UserAccount).where(UserAccount.id == row.id)
        )
        session.commit()

def test_user_accounts_unique_hub_user_id():
    hub_user_id = uuid.uuid4()
    suffix = _unique_suffix()
    with Session(engine) as session:
        first = UserAccount(
            username = f"hub_{suffix}",
            normalized_username = f"hub_{suffix}",
            hub_user_id = hub_user_id,
        )
        session.add(first)
        session.commit()

        duplicate = UserAccount(
            username = f"hub2_{suffix}",
            normalized_username = f"hub2_{suffix}",
            hub_user_id = hub_user_id,
        )
        with pytest.raises(IntegrityError):
            session.add(duplicate)
            session.flush()
        session.rollback()

    with Session(engine) as session:
        count = session.execute(
            select(func.count())
            .select_from(UserAccount)
            .where(UserAccount.hub_user_id == hub_user_id)
        ).scalar_one()
        assert count == 1
        session.execute(
            delete(UserAccount).where(UserAccount.hub_user_id == hub_user_id)
        )
        session.commit()
