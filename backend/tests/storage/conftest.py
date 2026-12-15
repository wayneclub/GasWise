import os
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest

from gaswise.providers.storage.postgres import PostgresPricingCache

DSN = os.environ.get("GASWISE_TEST_DATABASE_URL")


@pytest.fixture
async def store():
    if not DSN:
        pytest.skip("Requires disposable PostgreSQL with CREATEDB")
    # Claims pick any due job in the queue, so isolate even from other tests.
    name = "gw_isolated_" + uuid4().hex
    admin = await asyncpg.connect(DSN)
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        try:
            db = await PostgresPricingCache.connect(urlsplit(DSN)._replace(path="/" + name).geturl())
            try:
                yield db
            finally:
                await db.close()
        finally:
            await admin.execute(f"DROP DATABASE {name}")
    finally:
        await admin.close()
