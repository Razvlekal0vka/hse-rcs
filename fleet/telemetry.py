from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, delete, update
from .db import Sample, Robot, Command, Session, config
from .control import current, release, online
from .incidents import evaluate, rule


class Packet(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', allow_inf_nan=False)
    seq: int = Field(ge=0, lt=2**63)
    at: float
    charge: float = Field(ge=0, le=100)
    voltage: float = Field(ge=0)
    battery_temp: float = Field(ge=-40, le=120)
    motor_temp: float = Field(ge=-40, le=120)
    speed: float
    x: float
    y: float
    mode: Literal['manual','idle']
    estop: bool
    error: int = Field(ge=0)


def ingest(db, r, data, now):
    try:
        sample = Packet.model_validate(data)
        reason = 'Сдвиг времени' if abs(sample.at-now) > 300 else None
    except ValidationError as exc:
        err = exc.errors()[0]
        reason = str(err['loc'][0] if err['loc'] and err['type'] != 'extra_forbidden' else 'schema')
    if reason:
        r.rejected += 1
        r.reasons = {**r.reasons, reason:r.reasons.get(reason,0)+1}
        return {'error':reason}
    if db.scalar(select(Sample.id).filter_by(robot=r.id, seq=sample.seq)):
        return {'duplicate':True}
    db.add(Sample(robot=r.id, at=sample.at, received=now, seq=sample.seq, data=data))
    if not r.data or (sample.at,sample.seq) > (r.data['at'],r.data['seq']):
        if not online(r, now):
            r.hot = None
        r.last = now
        r.data = data
        r.estop = r.estop or sample.estop
        evaluate(db,r,now)
    return {'ok':True}


def maintain(db, now, cleanup=False):
    if cleanup:
        db.execute(delete(Sample).where(Sample.received < now-30*86400))
        db.execute(delete(Session).where(Session.expires <= now))
    db.execute(update(Command).where(Command.result == 'sent',Command.end < now-2).values(result='timeout'))
    for r in db.scalars(select(Robot).where(Robot.status == 'active')):
        lease = current(db,r.id)
        if lease and (lease.expires <= now or not online(r,now)
                      or not db.scalar(select(Session.token).filter_by(token=lease.token).where(Session.expires>now))):
            release(db,r,lease,now,'Истекла аренда или потеряна связь')
        if r.last and now-r.last > 10:
            cfg = config(db,r)
            if now-r.last > cfg.values['loss']:
                rule(db,r,cfg,now,'Потеря связи','warning',True,now-r.last)
