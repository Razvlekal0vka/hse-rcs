"""UTC timestamps are Unix seconds. Each service runs inside one transaction."""
import os
import time
from sqlalchemy import (JSON, BigInteger, Boolean, Column, Float, ForeignKey, Index,
                        Integer, String, UniqueConstraint, event, select, text)
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import declarative_base

engine = create_async_engine(os.getenv('DATABASE_URL', 'sqlite+aiosqlite:///fleet.db'))
if engine.dialect.name == 'sqlite':
    @event.listens_for(engine.sync_engine, 'connect')
    def foreign_keys(conn, _):
        conn.execute('PRAGMA foreign_keys=ON')

Base = declarative_base()


def pk():
    return Column(Integer, primary_key=True)


def robot_fk():
    return Column(ForeignKey('robot.id'), nullable=False, index=True)


class User(Base):
    __tablename__ = 'account'
    id = pk()
    login = Column(String, unique=True, nullable=False)
    password = Column(String, nullable=False)
    roles = Column(JSON, nullable=False)
    blocked = Column(Boolean, default=False)
    failures = Column(Integer, default=0)
    locked = Column(Float, default=0)


class Access(Base):
    __tablename__ = 'assignment'
    user = Column(ForeignKey('account.id'), primary_key=True)
    robot = Column(ForeignKey('robot.id'), primary_key=True)


class Session(Base):
    __tablename__ = 'login_session'
    token = Column(String, primary_key=True)
    user = Column(ForeignKey('account.id'))
    expires = Column(Float)


class Robot(Base):
    __tablename__ = 'robot'
    id = pk()
    name = Column(String, unique=True, nullable=False)
    serial = Column(String, unique=True, nullable=False)
    model = Column(String)
    site = Column(String)
    status = Column(String, default='active')
    digest = Column(String, unique=True)
    version = Column(Integer, default=1)
    last = Column(Float)
    data = Column(JSON)
    hot = Column(Float)
    rejected = Column(Integer, default=0)
    reasons = Column(JSON, default=dict)
    estop = Column(Boolean, default=False)
    scenario = Column(String, default='normal')
    demo = Column(Boolean, default=False)


class Config(Base):
    __tablename__ = 'config'
    id = pk()
    robot = robot_fk()
    version = Column(Integer)
    values = Column(JSON)
    author = Column(String)
    at = Column(Float, default=time.time)
    __table_args__ = (UniqueConstraint('robot', 'version'),)


class Sample(Base):
    __tablename__ = 'sample'
    id = pk()
    robot = robot_fk()
    seq = Column(BigInteger, nullable=False)
    at = Column(Float, nullable=False)
    received = Column(Float, default=time.time)
    data = Column(JSON)
    __table_args__ = (UniqueConstraint('robot', 'seq'), Index('history', 'robot', 'at'))


def partial(name, *fields, condition):
    return Index(name, *fields, unique=True, sqlite_where=text(condition),
                 postgresql_where=text(condition))


class Lease(Base):
    __tablename__ = 'lease'
    id = pk()
    robot = robot_fk()
    owner = Column(String)
    token = Column(String)
    start = Column(Float)
    expires = Column(Float)
    end = Column(Float)
    __table_args__ = (partial('single_owner', 'robot', condition='"end" IS NULL'),)


class Command(Base):
    __tablename__ = 'command'
    id = pk()
    robot = robot_fk()
    actor = Column(String)
    kind = Column(String)
    args = Column(JSON)
    start = Column(Float)
    end = Column(Float)
    count = Column(Integer, default=1)
    peak = Column(Float, default=0)
    result = Column(String)
    delay = Column(Float)


class Incident(Base):
    __tablename__ = 'incident'
    id = pk()
    robot = robot_fk()
    config = Column(ForeignKey('config.id'), nullable=False)
    kind = Column(String)
    severity = Column(String)
    status = Column(String, default='open')
    start = Column(Float)
    last = Column(Float)
    initial = Column(Float)
    worst = Column(Float)
    count = Column(Integer, default=1)
    normal = Column(Float)
    assigned = Column(String)
    taken = Column(Float)
    closed = Column(Float)
    timeline = Column(JSON, default=list)
    __table_args__ = (partial('one_live_incident', 'robot', 'kind', condition="status <> 'closed'"),)


class Event(Base):
    __tablename__ = 'audit'
    id = pk()
    at = Column(Float, default=time.time, index=True)
    actor = Column(String)
    robot = Column(Integer)
    kind = Column(String)
    result = Column(String)


def fields(row, *omit):
    return {c.name: getattr(row, c.name) for c in row.__table__.columns if c.name not in omit}


def audit(db, actor, kind, rid=None, result='OK'):
    db.add(Event(actor=actor, robot=rid, kind=kind, result=result))


def config(db, r):
    return db.scalar(select(Config).filter_by(robot=r.id, version=r.version))


class Error(Exception):
    def __init__(self, status, reason):
        self.status, self.reason = status, reason
        super().__init__(reason)


def require(condition, reason='Нет прав', status=403):
    if not condition:
        raise Error(status, reason)
