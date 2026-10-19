from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

SCHEMA = "langgraph_pg"


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)
