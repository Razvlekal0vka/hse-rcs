"""Exercise the actual simulator loop against ASGI in memory, without a TCP port."""
import asyncio
import json
import ssl
import time

import simulator
from test_fleet import register,post,robot


def test_process_protocol(client,monkeypatch):
    c = client
    item = register(c)
    rover = simulator.Rover()
    received = asyncio.Event()

    class Channel:
        async def __aenter__(self):
            self.context = robot(c,item['key'])
            self.ws = self.context.__enter__()
            return self

        async def __aexit__(self,*args):
            self.context.__exit__(*args)

        def __aiter__(self):
            return self

        async def __anext__(self):
            data = await self.recv()
            if json.loads(data)['t']=='finish':
                raise StopAsyncIteration
            return data

        async def recv(self):
            return await asyncio.to_thread(self.ws.receive_text)

        async def send(self,raw):
            self.ws.send_text(raw)
            if json.loads(raw)['t']=='sample':
                received.set()

    def connect(url,ssl,additional_headers):
        assert additional_headers['Authorization']=='Bearer '+item['key']
        return Channel()

    monkeypatch.setattr(simulator.websockets,'connect',connect)
    original=ssl.create_default_context
    monkeypatch.setattr(simulator.ssl,'create_default_context',lambda **kw:original())

    async def demo():
        run=asyncio.create_task(rover.run(item['key']))
        await asyncio.wait_for(received.wait(),3)
        for _ in range(50):
            if post(c,'state')['robots'][0]['online']:
                break
            await asyncio.sleep(.02)
        post(c,'take',robot=1)
        post(c,'drive',robot=1,speed=.5,turn=0)
        await asyncio.sleep(.08)
        assert rover.speed==.5
        await asyncio.sleep(.24)
        assert rover.speed==0
        post(c,'scenario',robot=1,scenario='fault')
        await asyncio.sleep(1.1)
        assert post(c,'incidents')['rows'][0]['kind']=='Ошибка привода'
        post(c,'estop',robot=1)
        await asyncio.sleep(.05)
        assert rover.estop
        c.portal.call(main.links[1].send_json,{'t':'finish'})
        await asyncio.wait_for(run,2)
    import main
    asyncio.run(demo())
