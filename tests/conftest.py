import os
import tempfile
import pytest
from fastapi.testclient import TestClient

directory = tempfile.TemporaryDirectory()
os.environ.update(DATABASE_URL='sqlite+aiosqlite:///'+directory.name+'/test.db',
                  ADMIN_PASSWORD='Test-Password-2026',DEMO='0')
import main
from fleet.db import Base,engine


@pytest.fixture
def client():
    async def reset():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()
    import asyncio
    asyncio.run(reset())
    with TestClient(main.app,base_url='https://testserver',headers={'x-fleet':'1'}) as c:
        yield c
