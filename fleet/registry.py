from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, delete, update, or_
from .db import User, Access, Session, Robot, Config, Lease, require, audit
from .security import hash_password, verify_password, sha256, new_token, _DUMMY_HASH
from .control import release

ROLES = {'admin','operator','engineer','viewer'}


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    low: float = Field(20, gt=0, le=100)
    critical: float = Field(10, ge=0, lt=100)
    temperature: float = Field(70, ge=-40, le=120)
    loss: int = Field(30, ge=10, le=300)
    limit: float = Field(1, gt=0, le=1)
    period: int = Field(1, ge=1, le=10)


def allowed(u, right):
    return 'admin' in u.roles or right == 'read' or bool(set(u.roles) & {
        'drive':{'operator'}, 'service':{'engineer'}, 'estop':{'operator','engineer'},
        'audit':{'operator','engineer'}}.get(right,set()))


def visible(db,u):
    query = select(Robot).order_by(Robot.id)
    if 'admin' not in u.roles:
        query = query.where(Robot.id.in_(select(Access.robot).filter_by(user=u.id)))
    return db.scalars(query).all()


def account(db, token, now):
    s = db.get(Session,token)
    require(s and s.expires > now, 'Войдите в систему',401)
    u = db.get(User,s.user)
    require(not u.blocked, 'Войдите в систему',401)
    return u


def login(db,p,now):
    name = p['login'].strip()[:64]
    u = db.scalar(select(User).filter_by(login=name))
    valid = verify_password(p['password'],u.password if u else _DUMMY_HASH)
    if not u or u.blocked or now < u.locked or not valid:
        if u and now >= u.locked:
            u.failures += 1
            if u.failures >= 5:
                u.locked, u.failures = now+900,0
        audit(db,name,'login',result='Вход отклонён')
        return {'error':'Вход отклонён'},401
    u.failures = 0
    token = new_token()
    db.add(Session(user=u.id,token=sha256(token),expires=now+43200))
    audit(db,name,'login')
    return {'cookie':token},200


def revoke(db,u,now,token=None,invalidate=True):
    for lease in db.scalars(select(Lease).filter_by(owner=u.login,end=None)):
        if token and token != lease.token:
            continue
        if invalidate or not allowed(u,'drive') or not (
                'admin' in u.roles or db.get(Access,(u.id,lease.robot))):
            release(db,db.get(Robot,lease.robot),lease,now,'Отзыв доступа')
    if invalidate:
        query = delete(Session).filter_by(user=u.id)
        db.execute(query.filter_by(token=token) if token else query)


def save_user(db, actor, p, now):
    u = db.get(User,p['id']) if p.get('id') else User(login=p['login'].strip())
    require(u and 0 < len(u.login) <= 64 and p['roles'] and set(p['roles']) <= ROLES,'Проверьте логин и роли',422)
    require(u != actor or ('admin' in p['roles'] and not p['blocked']), 'Сохраните себе доступ',409)
    if not u.id or p.get('password'):
        require(len(p['password'])>=10,'Пароль короче 10 символов',422)
        u.password = hash_password(p['password'])
        u.locked = u.failures = 0
    u.roles, u.blocked = sorted(set(p['roles'])), p['blocked']
    db.add(u)
    db.flush()
    db.execute(delete(Access).filter_by(user=u.id))
    for rid in set(p['robots']):
        require(db.get(Robot,rid),'Робот не найден',404)
        db.add(Access(robot=rid,user=u.id))
    db.flush()
    revoke(db,u,now,invalidate=u.blocked or bool(p.get('password')))
    audit(db,actor.login,'user',result=f'{u.login}: {u.roles}, блокировка {u.blocked}, роботы {p["robots"]}')


def register(db,p,actor):
    values = {k:p[k].strip() for k in ('name','model','serial','site')}
    require(all(values.values()),'Заполните все поля',422)
    require(not db.scalar(select(Robot.id).where(or_(Robot.name==values['name'],
            Robot.serial==values['serial']))),'Имя или серийный номер уже заняты',409)
    key = new_token()
    r = Robot(**values,digest=sha256(key))
    db.add(r)
    db.flush()
    db.add(Config(robot=r.id,version=1,values=Settings().model_dump(),author=actor))
    audit(db,actor,'register',r.id)
    return {'id':r.id,'key':key}


def configure(db,r,actor,p):
    values = Settings(**p['values'])
    require(values.low > values.critical,'Критический порог должен быть ниже предупредительного',422)
    changed = db.execute(update(Robot).where(Robot.id==r.id,Robot.version==p['version'])
                         .values(version=Robot.version+1))
    require(changed.rowcount,'Конфигурация уже изменена',409)
    r.hot = None
    db.add(Config(robot=r.id,version=r.version,values=values.model_dump(),author=actor))
    db.info['out'].append((r.id,dict(t='config',period=values.period)))
