"""Separate simulator process. Robot keys are read from stdin, never from argv."""
import asyncio
import json
import os
import ssl
import sys
import time
from collections import deque

import websockets


class Rover:
    def __init__(self):
        self.scenario = 'normal'
        self.mode = 'manual'
        self.estop = False
        self.x = self.y = self.speed = self.turn = self.deadline = 0.
        self.period = 1
        self.pending = deque(maxlen=290)

    def stop(self):
        self.speed = self.turn = 0.

    def tick(self,now):
        if now >= self.deadline:
            self.stop()

    def command(self,m):
        kind,args = m['action'],m['args']
        if kind == 'drive':
            if self.estop or self.mode!='manual' or time.time()-m['at'] > .25:
                return False
            self.speed,self.turn = args['speed'],args['turn']
            self.deadline = time.monotonic()+.275
        else:
            self.stop()
            if kind == 'estop':
                self.estop = True
            if kind == 'reset':
                self.estop = False
            if kind == 'mode':
                self.mode = args['mode']
        return True

    def packet(self):
        return dict(seq=time.time_ns()//1000,at=time.time(),
                    charge={'invalid':140,'discharge':7}.get(self.scenario,83),
                    voltage=52.,battery_temp=32.,motor_temp=75. if self.scenario=='hot' else 39.,
                    speed=self.speed,x=round(self.x,3),y=round(self.y,3),mode=self.mode,
                    estop=self.estop,error=int(self.scenario=='fault'))

    async def watchdog(self):
        last = time.monotonic()
        while True:
            now = time.monotonic()
            self.tick(now)
            self.x += (now-last)*self.speed
            self.y += (now-last)*self.turn
            last = now
            await asyncio.sleep(.01)

    async def transmit(self,ws):
        while True:
            self.pending.append(self.packet())
            if self.scenario!='offline':
                while self.pending:
                    await ws.send(json.dumps({'t':'sample','data':self.pending[0]}))
                    self.pending.popleft()
            await asyncio.sleep(self.period)

    async def run(self,key):
        ctx = ssl.create_default_context(cafile=os.getenv('CA_FILE','cert.pem'))
        url = os.getenv('SIM_URL','wss://localhost:8443/robot')
        async with websockets.connect(url,ssl=ctx,additional_headers={'Authorization':'Bearer '+key}) as ws:
            hello = json.loads(await ws.recv())
            self.period,self.estop = hello['period'],hello['estop']
            self.scenario = hello['scenario']
            tasks = [asyncio.create_task(self.watchdog()),asyncio.create_task(self.transmit(ws))]
            try:
                async for raw in ws:
                    m = json.loads(raw)
                    if m['t']=='scenario':
                        self.scenario = m['value']
                    elif m['t']=='config':
                        self.period = m['period']
                    elif m['t']=='cmd' and self.scenario!='offline':
                        ok = self.command(m)
                        await ws.send(json.dumps(dict(t='ack',id=m['id'],n=m['n'],ok=ok)))
            finally:
                self.stop()
                for task in tasks:
                    task.cancel()


async def main():
    keys = sys.stdin.readline().strip().split()
    if not 1 <= len(keys) <= 20:
        raise SystemExit('Нужно от 1 до 20 ключей')
    await asyncio.gather(*(Rover().run(k) for k in keys),return_exceptions=True)


if __name__=='__main__':
    asyncio.run(main())
