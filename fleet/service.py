"""API shared by HTTP and browser WebSocket."""
from sqlalchemy import select
from . import registry, control, incidents
from .security import sha256, new_token
from .db import (User, Access, Robot, Event, Sample, Command, Incident, Config,
                 config, fields, audit, require)

ACTIONS = {'take','release','beat','drive','stop','estop','reset','mode'}
SCENARIOS = {'normal','discharge','hot','offline','fault','invalid'}


def snapshot(db,u,token,robots,now):
    result = []
    for r in robots:
        lease = control.current(db,r.id)
        alarms = db.scalars(select(Incident).filter_by(robot=r.id).where(Incident.status!='closed')).all()
        last = db.scalar(select(Command).filter_by(robot=r.id).order_by(Command.id.desc()).limit(1))
        result.append(dict(**fields(r,'digest','hot','demo'), online=control.online(r,now),
                      connected=r.id in db.info['links'], settings=config(db,r).values,
                      owner=lease.owner if lease else '', mine=bool(lease and lease.token==token),
                      delay=last.delay if last else None,
                      alerts=[[a.kind,a.severity] for a in alarms]))
    return dict(login=u.login,roles=u.roles,robots=result,now=now)


def history(db,u,robots,p,now):
    action = p['action']
    start, end = float(p.get('start',0)),float(p.get('end',now))
    require(0 <= start < end < 1e12,'Проверьте период',422)
    selected = [r for r in robots if not p.get('site') or r.site==p['site']]
    if action in ('report','csv'):
        rows = incidents.report(db,selected,start,min(now,end)) if start < now else []
        return {'rows':rows} if action=='report' else {'csv':incidents.export(rows)}
    model, keys = {'audit':(Event,['actor','kind']), 'commands':(Command,['actor','kind']),
                   'incidents':(Incident,['kind','status','severity']), 'history':(Sample,[])}[action]
    when = model.at if model in (Event,Sample) else model.start
    query = select(model).where(when >= start,when < end)
    if action in ('audit','commands'):
        require(registry.allowed(u,'audit'))
        if 'admin' not in u.roles:
            query = query.where(model.actor == u.login)
    if action != 'audit' or p.get('robot'):
        query = query.where(model.robot.in_([r.id for r in selected]))
    for k in keys:
        if p.get(k):
            query = query.where(getattr(model,k)==p[k])
    if action == 'history':
        # Keep representative points from the whole time window.
        step = max(1,int((end-start)/600))
        from sqlalchemy import func, Integer
        ids = query.with_only_columns(func.max(Sample.id)).group_by((Sample.at/step).cast(Integer))
        query = select(Sample).where(Sample.id.in_(ids))
    return {'rows':[fields(i) for i in db.scalars(query.order_by(when.desc()).limit(1000))]}


def dispatch(db,token,p,now):
    action = p['action']
    if action == 'login':
        return registry.login(db,p,now)
    u = registry.account(db,token,now)
    db.info['actor'] = u.login
    robots = registry.visible(db,u)
    rid = p.get('robot')
    r = next((x for x in robots if x.id==rid),None)
    if rid is not None:
        require(r,'Не найдено',404)
        robots = [r]
    if action == 'state':
        return snapshot(db,u,token,robots,now),200
    if action in ('audit','commands','incidents','history','report','csv'):
        return history(db,u,robots,p,now),200
    if action in ('users','user','register','rotate','retire','delete','scenario','simulate','status'):
        require(registry.allowed(u,'admin'))
    if action == 'logout':
        registry.revoke(db,u,now,token)
    elif action == 'users':
        return {'rows':[dict(id=a.id,login=a.login,roles=a.roles,blocked=a.blocked,
                 robots=list(db.scalars(select(Access.robot).filter_by(user=a.id)))) for a in db.scalars(select(User))]},200
    elif action == 'user':
        registry.save_user(db,u,p,now)
        return {},200
    elif action == 'register':
        return registry.register(db,p,u.login),201
    else:
        require(r,'Не найдено',404)
        if action in ACTIONS:
            require(registry.allowed(u,'estop' if action=='estop' else 'drive'))
            control.control(db,r,u,token,p,now)
            if action not in ('take','release'):
                return {},200
        elif action == 'versions':
            return {'rows':[fields(c) for c in db.scalars(select(Config).filter_by(robot=rid)
                    .order_by(Config.version.desc()))]},200
        elif action == 'configure':
            require(registry.allowed(u,'service'))
            registry.configure(db,r,u.login,p)
        elif action == 'transition':
            require(registry.allowed(u,'service'))
            item = db.get(Incident,p['id'])
            require(item and item.robot==rid,'Не найдено',404)
            incidents.transition(db,item,u.login,p['target'],p.get('comment',''),now)
            audit(db,u.login,action,rid,f"#{item.id} → {p['target']}")
            return {},200
        elif action == 'delete':
            require(False,'Выведите робота из эксплуатации для сохранения истории',409)
        elif action in ('rotate','retire','status'):
            status = 'retired' if action=='retire' else (p['status'] if action=='status' else r.status)
            require(status in ('active','service','retired') and r.status!='retired','Недопустимый статус',409)
            r.status = status
            if status!='active' or action=='rotate':
                control.release(db,r,control.current(db,rid),now,'Отключение робота')
                db.info['out'].append((rid,{'t':'close'}))
                r.last = None
                r.demo = False
            if action == 'rotate':
                key = new_token()
                r.digest = sha256(key)
                audit(db,u.login,action,rid)
                return {'key':key},200
        elif action == 'simulate':
            require(r.status=='active' and r.id not in db.info['links'] and sha256(p['key'])==r.digest,
                    'Проверьте ключ и состояние робота',409)
            db.info['spawn'].append(p['key'])
        elif action == 'scenario':
            require(p['scenario'] in SCENARIOS,'Неизвестный сценарий',422)
            require(r.id in db.info['links'],'Симулятор отключён',409)
            r.scenario = p['scenario']
            db.info['out'].append((rid,dict(t='scenario',value=r.scenario)))
        else:
            require(False,'Неизвестное действие',422)
    detail = {'scenario':p.get('scenario'),'status':p.get('status')}.get(action,'OK')
    audit(db,u.login,action,rid,detail)
    return {},200
