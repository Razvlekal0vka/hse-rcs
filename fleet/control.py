from sqlalchemy import select, update, insert, literal
from .db import Command, Lease, audit, require, config
from .incidents import rule


def current(db, rid):
    return db.scalar(select(Lease).filter_by(robot=rid, end=None))


def online(r, now):
    return bool(r.status == 'active' and r.last and now-r.last <= 10)


def send(db, r, actor, kind, args, now):
    last = db.scalar(select(Command).filter_by(robot=r.id).order_by(Command.id.desc()).limit(1))
    if (kind == 'drive' and last and last.kind == kind and last.actor == actor
            and now-last.end < .3 and last.result != 'rejected'):
        cmd = last
        cmd.count += 1
        cmd.end = now
        cmd.args = args
        cmd.peak = max(cmd.peak, abs(args['speed']))
        cmd.result = 'sent'
    else:
        cmd = Command(robot=r.id, actor=actor, kind=kind, args=args, start=now,
                      end=now, peak=abs(args.get('speed',0)), result='sent')
        db.add(cmd)
        audit(db, actor, kind, r.id)
    db.flush()
    db.info['out'].append((r.id, dict(t='cmd', id=cmd.id, n=cmd.count, action=kind, args=args, at=now)))


def release(db, r, lease, now, reason):
    if lease:
        lease.end = min(now, lease.expires)
        send(db, r, lease.owner, 'stop', {}, now)
        audit(db, lease.owner, 'release', r.id, reason)


def control(db, r, user, token, p, now):
    action = p['action']
    lease = current(db, r.id)
    if lease and lease.expires <= now:
        release(db, r, lease, now, 'Истекло время аренды')
        lease = None
    owned = lease and lease.token == token and lease.owner == user.login
    if action == 'release':
        require(owned, 'Нет аренды', 409)
        release(db, r, lease, now, 'Оператор отдал управление')
        return
    require(online(r, now) and r.id in db.info['links'] and r.scenario != 'offline',
            'Робот не на связи', 409)
    if action == 'take':
        if lease:
            reason = p.get('reason','').strip()
            require('admin' in user.roles and reason, 'Управляет '+lease.owner, 409)
            release(db, r, lease, now, 'Перехват: '+reason)
        # Insert only if free. The partial index guards competitors in another transaction.
        occupied = select(Lease.id).filter_by(robot=r.id,end=None).exists()
        values = select(literal(r.id),literal(token),literal(user.login),
                        literal(now),literal(now+10)).where(~occupied)
        claimed = db.execute(insert(Lease.__table__).from_select(
            ['robot','token','owner','start','expires'],values).returning(Lease.id)).scalar()
        require(claimed is not None, 'Робот занят', 409)
        return
    if action != 'estop':
        require(owned, 'Нет аренды', 409)
    if action == 'beat':
        lease.expires = now+10
        return
    require(not r.estop or action in ('estop','reset','stop'), 'Аварийный стоп', 409)
    args = {}
    cfg = config(db, r)
    if action == 'drive':
        for key in ('speed','turn'):
            v = p[key]
            require(type(v) in (int,float) and -1 <= v <= 1, 'Команда вне диапазона', 422)
            limit = cfg.values['limit']
            args[key] = max(-limit, min(limit,v))
    elif action == 'mode':
        require(p['mode'] in ('manual','idle'), 'Неизвестный режим', 422)
        args['mode'] = p['mode']
    elif action in ('estop','reset'):
        r.estop = action == 'estop'
        rule(db, r, cfg, now, 'Аварийный стоп', 'info', r.estop, int(r.estop))
    else:
        require(action == 'stop', 'Неизвестная команда', 422)
    send(db, r, user.login, action, args, now)


def ack(db, r, p, now):
    db.execute(update(Command).where(Command.robot == r.id, Command.id == p['id'],
               Command.count == p['n'], Command.result == 'sent')
               .values(result='confirmed' if p['ok'] else 'refused', delay=1000*(now-Command.end)))
