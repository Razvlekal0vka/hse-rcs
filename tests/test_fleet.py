import time
from fastapi.testclient import TestClient
from simulator import Rover


def post(c,action,status=200,**p):
    res = c.post('/api',json=dict(action=action,**p))
    assert res.status_code==status,(action,res.text)
    return res.json()


def login(c,name='admin'):
    post(c,'login',login=name,password='Test-Password-2026')


def register(c):
    login(c)
    return post(c,'register',201,name='TCT',site='A',serial='01',model='TCT')


def robot(c,key):
    return c.websocket_connect('wss://testserver/robot',headers={'authorization':'Bearer '+key})


def packet(ws,**values):
    ws.send_json({'t':'sample','data':{**Rover().packet(),**values}})
    return ws.receive_json()


def test_control(client):
    c = client
    item = register(c)
    with robot(c,item['key']) as ws:
        assert ws.receive_json()['t']=='hello'
        assert packet(ws)['ok']
        post(c,'take',robot=1)
        post(c,'drive',robot=1,speed=.5,turn=0)
        msg = ws.receive_json()
        assert msg['action']=='drive'
        ws.send_json(dict(t='ack',id=msg['id'],n=1,ok=True))
        post(c,'estop',robot=1)
        assert ws.receive_json()['action']=='estop'
        post(c,'drive',409,robot=1,speed=.5,turn=0)
        assert post(c,'state')['robots'][0]['estop']
        assert post(c,'commands')['rows'][-1]['result']=='confirmed'

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import asyncio
import os
import pytest
from sqlalchemy import select,func
import main
from fleet.db import Robot,Sample,Lease,Incident,Command,Config
from fleet.incidents import online_seconds,report,export
from fleet.telemetry import ingest,maintain
from fleet.security import COOKIE


def sql(c,fn):
    return c.portal.call(main.transaction,fn)


def user(c,name,roles,ids=[1],uid=None,blocked=False):
    return post(c,'user',id=uid,login=name,roles=roles,robots=ids,blocked=blocked,
                password='' if uid else 'Test-Password-2026')


def test_home_and_demo(client,monkeypatch):
    c = client
    monkeypatch.setenv('DEMO','1')
    for path in ['/','/static/app.js','/static/style.css']:
        assert c.get(path).status_code==200
    assert c.post('/api',json={},headers={'x-fleet':'0'}).status_code==403
    assert c.get('/api/robots/1').status_code==401


def test_seed(monkeypatch):
    monkeypatch.setenv('DEMO','1')
    async def reset():
        async with main.engine.begin() as conn:
            await conn.run_sync(main.Base.metadata.drop_all)
        await main.engine.dispose()
    asyncio.run(reset())
    async def noop(keys):
        pass
    monkeypatch.setattr(main,'spawn',noop)
    with TestClient(main.app,base_url='https://testserver',headers={'x-fleet':'1'}) as c:
        login(c)
        assert len(post(c,'state')['robots'])==3
        assert len(post(c,'users')['rows'])==5
        login(c,'operator')
        assert len(post(c,'state')['robots'])==2
        with c.websocket_connect('wss://testserver/live',headers={'origin':'https://testserver'}) as ws:
            ws.send_json(dict(action='state',robot=3))
            assert ws.receive_json()['status']==404


def test_registration_rotation(client):
    c=client
    item=register(c)
    post(c,'register',409,name='TCT2',model='TCT',serial='01',site='A')
    with robot(c,item['key']) as ws:
        ws.receive_json()
        assert packet(ws)['ok']
        key=post(c,'rotate',robot=1)['key']
        assert ws.receive()['type']=='websocket.close'
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect),robot(c,item['key']):
        pass
    with robot(c,key) as ws:
        assert ws.receive_json()['t']=='hello'
    post(c,'delete',409,robot=1)
    post(c,'retire',robot=1)
    assert len(post(c,'history',robot=1)['rows'])==1


def test_accounts(client):
    c=client
    register(c)
    user(c,'other',['viewer'],[])
    user(c,'service',['engineer','viewer'])
    user(c,'observer',['viewer'])
    login(c,'other')
    assert c.get('/api/robots/1').status_code==404
    post(c,'history',404,robot=1)
    login(c,'observer')
    post(c,'configure',403,robot=1)
    post(c,'audit',403)
    login(c,'service')
    post(c,'take',403,robot=1)
    post(c,'configure',robot=1,version=1,values={'low':15})
    post(c,'configure',409,robot=1,version=1,values={'low':17})
    versions=post(c,'versions',robot=1)['rows']
    assert versions[0]['values']['low']==15 and len(versions)==2
    login(c)
    user(c,'service',['viewer','engineer'],uid=3)
    login(c,'service')
    post(c,'take',403,robot=1)
    post(c,'configure',robot=1,version=2,values=versions[1]['values'])
    assert post(c,'state')['robots'][0]['settings']['low']==20


def test_lockout(client):
    c=client
    for i in range(5):
        post(c,'login',401,login='admin',password='incorrect')
    post(c,'login',401,login='admin',password='Test-Password-2026')
    assert 895<sql(c,lambda db: db.get(main.User,1).locked)-time.time()<=900


def test_packets(client):
    c=client
    item=register(c)
    with robot(c,item['key']) as ws:
        ws.receive_json()
        assert 'error' in packet(ws,charge=140)
        assert 'error' in packet(ws,at=time.time()+3600)
        sample=Rover().packet()
        del sample['seq']
        ws.send_json(dict(t='sample',data=sample))
        assert 'error' in ws.receive_json()
        assert post(c,'state')['robots'][0]['rejected']==3
        assert sql(c,lambda db:db.scalar(select(func.count(Sample.id))))==0
        assert packet(ws,seq=42)['ok']
        for i in range(5):
            ws.send_json(dict(t='sample',data={**sample,'seq':42}))
        for i in range(5):
            assert ws.receive_json()['duplicate']
        assert sql(c,lambda db:db.scalar(select(func.count(Sample.id))))==1
        assert packet(ws,seq=41,at=time.time()-100,charge=11)['ok']
        assert post(c,'state')['robots'][0]['data']['seq']==42
        assert 'error' in packet(ws,robot=2)


def test_incidents(client):
    c=client
    register(c)
    def samples(db):
        r=db.get(Robot,1)
        t=time.time()-30
        for i in range(20):
            ingest(db,r,{**Rover().packet(),'at':t+i,'motor_temp':75.+i},t+i)
        ingest(db,r,Rover().packet(),time.time())
    sql(c,samples)
    rows=post(c,'incidents')['rows']
    assert len(rows)==1 and rows[0]['worst']==94 and rows[0]['normal']
    post(c,'configure',robot=1,version=1,values={'temperature':60})
    post(c,'transition',robot=1,id=1,target='working')
    post(c,'transition',422,robot=1,id=1,target='closed')
    post(c,'transition',robot=1,id=1,target='closed',comment='Остывание')
    post(c,'transition',409,robot=1,id=1,target='open')
    item=post(c,'incidents')['rows'][0]
    assert item['config']==1 and item['status']=='closed' and item['assigned']=='admin'
    assert post(c,'report')['rows'][0]['Инциденты']==1
    assert 'Перегрев' in c.post('/api',json={'action':'csv'}).text


def test_offline(client):
    c=client
    item=register(c)
    with robot(c,item['key']) as ws:
        ws.receive_json()
        packet(ws)
        post(c,'take',robot=1)
        def lapse(db):
            db.get(Robot,1).last-=35
            maintain(db,time.time())
        sql(c,lapse)
        assert ws.receive_json()['action']=='stop'
        assert post(c,'incidents')['rows'][0]['kind']=='Потеря связи'
        post(c,'drive',409,robot=1,speed=1,turn=0)
        packet(ws)
        assert post(c,'incidents')['rows'][0]['normal']
        assert not post(c,'state')['robots'][0]['owner']


def test_watchdog():
    r=Rover()
    assert r.command({'action':'drive','args':{'speed':.5,'turn':0},'at':time.time()})
    assert r.speed==.5
    r.tick(time.monotonic()+.3)
    assert r.speed==0


def test_report(client):
    assert online_seconds(range(0,18*3600),0,86400)==64809
    def build(db):
        for t in range(0,64800,10):
            db.add(Sample(robot=1,seq=t,at=t,received=t,data={}))
        for label in ['Перегрев','Ошибка привода']:
            db.add(Incident(robot=1,config=1,kind=label,start=100,taken=150,closed=190,status='closed'))
        return report(db,[db.get(Robot,1)],0,86400)
    register(client)
    rows=sql(client,build)
    assert rows[0]['Доступность, %']==75 and rows[0]['Инциденты']==2
    assert rows[0]['Реакция, с']==50 and rows[0]['Устранение, с']==90
    assert '75.0' in export(rows)


def test_revoke(client):
    c=client
    item=register(c)
    user(c,'driver',['operator'])
    root=c.cookies.get(COOKIE)
    with robot(c,item['key']) as ws:
        ws.receive_json()
        packet(ws)
        login(c,'driver')
        driver=c.cookies.get(COOKIE)
        post(c,'take',robot=1)
        post(c,'drive',robot=1,speed=1,turn=0)
        assert ws.receive_json()['action']=='drive'
        c.cookies.clear()
        c.cookies.set(COOKIE,root)
        post(c,'drive',409,robot=1,speed=1,turn=0)
        user(c,'driver',['operator'],[],2)
        assert ws.receive_json()['action']=='stop'
        assert c.get('/api/robots/1',headers={'cookie':COOKIE+'='+driver}).status_code==404
        user(c,'driver',['operator'],[],2,True)
        assert c.get('/api/robots/1',headers={'cookie':COOKIE+'='+driver}).status_code==401


def test_races(client):
    c=client
    item=register(c)
    for i in range(10):
        user(c,'driver'+str(i),['operator'])
    tokens=[]
    for i in range(10):
        login(c,'driver'+str(i))
        tokens.append(c.cookies.get(COOKIE))
    login(c)
    def request(action,token,**values):
        return c.post('/api',json=dict(action=action,robot=1,**values),
                      headers={'cookie':COOKIE+'='+token}).status_code
    with robot(c,item['key']) as ws, ThreadPoolExecutor(10) as pool:
        ws.receive_json()
        for n in range(50):
            packet(ws)
            barrier=Barrier(10)
            def take(token):
                barrier.wait(timeout=10)
                return request('take',token)
            codes=list(pool.map(take,tokens))
            assert sorted(codes)==[200]+[409]*9
            assert request('release',tokens[codes.index(200)])==200
            assert ws.receive_json()['action']=='stop'
            barrier=Barrier(2)
            def edit(v):
                barrier.wait(timeout=10)
                return request('configure',c.cookies.get(COOKIE),version=n+1,values={'low':v})
            assert sorted(pool.map(edit,[18,19]))==[200,409]
            assert ws.receive_json()['t']=='config'


def test_lease_timeout_and_takeover(client):
    c=client
    item=register(c)
    user(c,'pilot',['operator'])
    with robot(c,item['key']) as ws:
        ws.receive_json()
        packet(ws)
        login(c,'pilot')
        post(c,'take',robot=1)
        login(c)
        post(c,'take',409,robot=1)
        post(c,'take',robot=1,reason='Проверка смены оператора')
        assert ws.receive_json()['action']=='stop'
        assert post(c,'state')['robots'][0]['mine']
        post(c,'beat',robot=1)
        def expire(db):
            lease=db.scalar(select(Lease).filter_by(end=None))
            lease.expires=time.time()-.1
            maintain(db,time.time())
        sql(c,expire)
        assert ws.receive_json()['action']=='stop'
        assert not post(c,'state')['robots'][0]['mine']


def test_limits_retention_and_burst(client):
    c=client
    item=register(c)
    with robot(c,item['key']) as ws:
        ws.receive_json()
        packet(ws)
        post(c,'configure',robot=1,version=1,values={'limit':.4})
        ws.receive_json()
        post(c,'take',robot=1)
        for i in range(3):
            post(c,'drive',robot=1,speed=1,turn=0)
            msg=ws.receive_json()
            assert msg['args']['speed']==.4 and msg['n']==i+1
        post(c,'stop',robot=1)
        ws.receive_json()
        commands=post(c,'commands',kind='drive')['rows']
        assert len(commands)==1 and commands[0]['peak']==.4 and commands[0]['count']==3
        def expire(db):
            db.scalar(select(Sample)).received-=31*86400
            maintain(db,time.time()+3,True)
        sql(c,expire)
        assert not post(c,'history',robot=1)['rows']
        assert post(c,'commands')['rows'][0]['result']=='timeout'
