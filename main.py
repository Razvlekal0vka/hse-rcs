import asyncio
import logging
import os
import sys
import time
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.ext.asyncio import AsyncSession

from fleet import registry, service, telemetry, control
from fleet.db import Base, Robot, User, Command, engine, Error, audit, config, require
from fleet.security import COOKIE, sha256, hash_password, new_token

links = {}
children = set()
lock = asyncio.Lock()


async def spawn(keys):
    proc = await asyncio.create_subprocess_exec(sys.executable,'simulator.py',stdin=asyncio.subprocess.PIPE,
            env={k:v for k,v in os.environ.items() if k in ('PATH','SIM_URL','CA_FILE','HOME','LANG')})
    children.add(proc)
    proc.stdin.write((' '.join(keys)+'\n').encode())
    proc.stdin.close()
    async def reap():
        await proc.wait()
        children.discard(proc)
    asyncio.create_task(reap())


async def transaction(fn,p=None):
    """Single-worker ordering keeps socket delivery in commit order."""
    async with lock, AsyncSession(engine, expire_on_commit=False) as db:
        db.info.update(out=[],spawn=[],links=links)
        try:
            result = await db.run_sync(fn)
            await db.commit()
        except (Error,IntegrityError,StatementError,KeyError,ValueError,TypeError,AttributeError,OverflowError) as exc:
            await db.rollback()
            if p is None:
                raise
            if isinstance(exc,Error):
                reason,status = exc.reason,exc.status
            elif isinstance(exc,IntegrityError):
                reason,status = 'Запись уже существует или объект занят',409
            else:
                reason,status = 'Проверьте поля запроса',422
            actor = db.info.get('actor','—')
            rid = p.get('robot')
            rid = rid if type(rid)==int and 0 < rid < 2**31 else None
            action = str(p.get('action',''))[:32]
            audit(db,actor,action,rid,reason)
            if action in service.ACTIONS - {'take','release','beat'} and rid and await db.get(Robot,rid):
                now = time.time()
                db.add(Command(robot=rid,actor=actor,kind=action,start=now,end=now,result='rejected',
                               args={'reason':reason,**{k:p[k] for k in ('speed','turn','mode') if k in p}}))
            await db.commit()
            return {'error':reason},status
        for rid,msg in db.info['out']:
            ws = links.get(rid)
            if ws:
                try:
                    if msg['t']=='close':
                        links.pop(rid,None)
                        await ws.close(code=1008)
                    else:
                        await asyncio.wait_for(ws.send_json(msg),.2)
                except (RuntimeError,OSError,TimeoutError,WebSocketDisconnect):
                    links.pop(rid,None)
        if db.info['spawn']:
            await spawn(db.info['spawn'])
        return result


def seed(db):
    demo = os.getenv('DEMO','1')=='1'
    keys = []
    if not db.scalar(select(User.id).limit(1)):
        password = os.environ['ADMIN_PASSWORD']
        if len(password)<10:
            raise ValueError('ADMIN_PASSWORD: минимум 10 символов')
        pwd = hash_password(password)
        db.add(User(login='admin',roles=['admin'],password=pwd))
        if demo:
            for i in range(1,4):
                item = registry.register(db,dict(name=f'Follo TCT · {i:02}',serial=f'TCT-{i:03}',
                            model='TCT 4.1',site='Север' if i<3 else 'Юг'),'Система')
                db.get(Robot,item['id']).demo = True
                keys.append(item['key'])
            for login,role,ids in [('operator','operator',[1,2]),('operator2','operator',[2,3]),
                                    ('engineer','engineer',[1,2,3]),('viewer','viewer',[1])]:
                registry.save_user(db,db.scalar(select(User).filter_by(login='admin')),
                        dict(login=login,password=password,roles=[role],robots=ids,blocked=False),time.time())
    elif demo:
        for r in db.scalars(select(Robot).filter_by(demo=True,status='active')):
            key = new_token()
            r.digest = sha256(key)
            keys.append(key)
            audit(db,'Система','rotate',r.id,'Запуск демостенда')
    return keys


async def background(keys):
    await asyncio.sleep(.6)
    if keys:
        await spawn(keys)
    i = 0
    while True:
        try:
            await transaction(lambda db: telemetry.maintain(db,time.time(),i%3600==0))
        except Exception:
            logging.exception('Ошибка обслуживания')
        i += 1
        await asyncio.sleep(.5)


@asynccontextmanager
async def lifespan(app):
    global lock
    lock = asyncio.Lock()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    task = asyncio.create_task(background(await transaction(seed)))
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    for proc in list(children):
        if proc.returncode is None:
            proc.terminate()
        await proc.wait()
    links.clear()
    await engine.dispose()


app = FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
app.mount('/static',StaticFiles(directory='static'))


@app.get('/')
async def index():
    return FileResponse('static/index.html')


async def call(client,p):
    token = sha256(client.cookies.get(COOKIE,''))
    return await transaction(lambda db: service.dispatch(db,token,p,time.time()),p)


@app.post('/api')
@app.get('/api/robots/{rid}')
async def api(request:Request,rid:int=None):
    if request.method=='POST':
        if request.headers.get('x-fleet')!='1':
            return JSONResponse({'error':'CSRF'},403)
        try:
            p = await request.json()
            if not isinstance(p,dict):
                raise ValueError
        except ValueError:
            return JSONResponse({'error':'Неверный JSON'},400)
    else:
        p = dict(action='state',robot=rid)
    data,status = await call(request,p)
    cookie = data.pop('cookie',None)
    if 'csv' in data:
        return Response(data['csv'],media_type='text/csv',headers={'Content-Disposition':'attachment; filename=report.csv'})
    response = JSONResponse(data,status,headers={'Cache-Control':'no-store'})
    if cookie:
        response.set_cookie(COOKIE,cookie,secure=True,httponly=True,samesite='strict',max_age=43200)
    if p.get('action')=='logout':
        response.delete_cookie(COOKIE)
    return response


@app.websocket('/live')
async def live(ws:WebSocket):
    if ws.headers.get('origin')!='https://'+ws.headers.get('host',''):
        return await ws.close(code=1008)
    await ws.accept()
    try:
        while True:
            p = await ws.receive_json()
            if not isinstance(p,dict) or p.get('action') not in service.ACTIONS | {'state'}:
                return await ws.close(code=1008)
            data,status = await call(ws,p)
            await ws.send_json(dict(data=data,status=status,action=p['action']))
            if status in (401,404):
                return await ws.close(code=1008)
    except (WebSocketDisconnect,ValueError,RuntimeError):
        pass


@app.websocket('/robot')
async def robot(ws:WebSocket):
    digest = sha256(ws.headers.get('authorization','').removeprefix('Bearer '))
    def identify(db):
        r = db.scalar(select(Robot).filter_by(digest=digest,status='active'))
        if not r or r.id in links or len(links)>=20:
            audit(db,'Робот','connect',result='Отказ подключения')
            return
        audit(db,'Робот','connect',r.id)
        return r.id,dict(t='hello',period=config(db,r).values['period'],estop=r.estop,scenario=r.scenario)
    info = await transaction(identify)
    if not info:
        return await ws.close(code=1008)
    rid,hello = info
    links[rid] = ws
    try:
        await ws.accept()
        await ws.send_json(hello)
        while True:
            m = await ws.receive_json()
            def process(db):
                r = db.get(Robot,rid)
                require(links.get(rid)==ws and r.digest==digest and r.status=='active')
                if m['t']=='sample':
                    return telemetry.ingest(db,r,m['data'],time.time())
                if m['t']=='ack':
                    control.ack(db,r,m,time.time())
            answer = await transaction(process)
            if answer:
                await ws.send_json(dict(t='receipt',**answer))
    except (WebSocketDisconnect,RuntimeError,KeyError,TypeError,ValueError,Error):
        pass
    finally:
        if links.get(rid)==ws:
            links.pop(rid,None)
