from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def create_db_engine(url: str) -> Engine:
    connect_args = {}
    if url.startswith("postgresql"):
        # Favor trigram/btree indexes for the small in-memory-hot catalogue;
        # the default cost of 4 makes broad ILIKE searches seq-scan instead.
        connect_args["options"] = "-c random_page_cost=1.1"
    return create_engine(
        url, pool_pre_ping=True, future=True, connect_args=connect_args
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
