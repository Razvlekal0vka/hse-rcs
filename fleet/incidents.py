import csv
import io
from collections import Counter
from statistics import mean
from sqlalchemy import select, update
from .db import Incident, Lease, Sample, Command, config, require


def rule(db, r, cfg, now, kind, severity, active, value, low=False):
    item = db.scalar(select(Incident).filter_by(robot=r.id, kind=kind)
                     .where(Incident.status != 'closed'))
    if not active:
        if item and item.normal is None:
            item.normal = now
            item.timeline = [*item.timeline, [now, 'Система', 'Нормализовалось']]
        return
    if item is None:
        db.add(Incident(robot=r.id, config=cfg.id, start=now, last=now, initial=value,
                        worst=value, severity=severity, kind=kind,
                        timeline=[[now, 'Система', 'Открыт']]))
    else:
        if item.normal is not None:
            item.timeline = [*item.timeline, [now, 'Система', 'Повторное срабатывание']]
        item.normal = None
        item.count += 1
        item.last = now
        item.worst = (min if low else max)(item.worst, value)


def evaluate(db, r, now):
    cfg = config(db, r)
    c, d = cfg.values, r.data
    temp = max(d['battery_temp'], d['motor_temp'])
    if temp <= c['temperature']:
        r.hot = None
    elif r.hot is None:
        r.hot = now
    rule(db, r, cfg, now, 'Перегрев', 'critical', r.hot is not None and now-r.hot > 10, temp)
    for key, label, level in [('low','Низкий заряд','warning'), ('critical','Критический заряд','critical')]:
        rule(db, r, cfg, now, label, level, d['charge'] < c[key], d['charge'], True)
    rule(db, r, cfg, now, 'Ошибка привода', 'critical', d['error'] != 0, d['error'])
    rule(db, r, cfg, now, 'Аварийный стоп', 'info', r.estop, int(r.estop))
    rule(db, r, cfg, now, 'Потеря связи', 'warning', False, 0)


def transition(db, item, actor, target, comment, now):
    expected = {'working':'open', 'closed':'working'}.get(target)
    require(expected and item.status == expected, 'Недопустимый переход', 409)
    require(target != 'closed' or comment.strip(), 'Укажите причину закрытия', 422)
    values = dict(assigned=actor, taken=now) if target == 'working' else dict(closed=now)
    line = 'В работе' if target == 'working' else 'Закрыт'
    changed = db.execute(update(Incident).where(Incident.id == item.id, Incident.status == expected)
                         .values(**values, status=target,
                                 timeline=[*item.timeline, [now, actor, line+' '+comment]]))
    require(changed.rowcount, 'Статус уже изменён', 409)


def online_seconds(times, start, end):
    # Union of half-open freshness windows, clipped to the reporting period.
    total, right = 0, start
    for t in times:
        upper = min(end, t+10)
        total += max(0, upper-max(t, right))
        right = max(right, upper)
    return total


def report(db, robots, start, end):
    rows = []
    for r in robots:
        times = db.scalars(select(Sample.received).filter_by(robot=r.id)
            .where(Sample.received.between(start-10, end)).order_by(Sample.received))
        up = online_seconds(times, start, end)
        items = db.scalars(select(Incident).filter_by(robot=r.id)
                           .where(Incident.start >= start, Incident.start < end)).all()
        leases = db.scalars(select(Lease).filter_by(robot=r.id).where(Lease.start < end, Lease.expires > start))
        manual = sum(max(0, min(end, x.end or x.expires)-max(start, x.start)) for x in leases)
        stops = db.scalars(select(Command.id).filter_by(robot=r.id, kind='estop')
                  .where(Command.start >= start, Command.start < end, Command.result != 'rejected')).all()
        def avg(key):
            values = [getattr(i,key)-i.start for i in items if getattr(i,key) and getattr(i,key) <= end]
            return round(mean(values),2) if values else ''
        def counts(key):
            return ', '.join(f'{k} × {v}' for k,v in Counter(getattr(i,key) for i in items).items())
        rows.append({'Робот':r.name, 'Участок':r.site, 'Связь, с':round(up,2),
                     'Доступность, %':round(100*up/(end-start),3), 'Инциденты':len(items),
                     'Типы':counts('kind'), 'Важность':counts('severity'), 'Реакция, с':avg('taken'),
                     'Устранение, с':avg('closed'), 'Управление, с':round(manual,2), 'Аварийные стопы':len(stops)})
    return rows


def export(rows):
    stream = io.StringIO()
    writer = csv.writer(stream, delimiter=';')
    if rows:
        writer.writerow(rows[0])
    for row in rows:
        writer.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v
                         for v in row.values()])
    return '\ufeff'+stream.getvalue()
