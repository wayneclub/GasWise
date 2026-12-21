import json

import pytest

from gaswise.providers.storage import migrations
from gaswise.providers.storage.migrations import MigrationError


async def test_adopt_allows_retired_station_history_but_rejects_other_extra_tables(monkeypatch):
    expected = json.loads((migrations.DIRECTORY / "baseline.json").read_text())

    async def fake_catalog(_conn):
        return {**expected, "station_history": ["id:integer!", []]}

    monkeypatch.setattr(migrations, "catalog", fake_catalog)
    assert await migrations.adopt(None) is True

    async def unexpected_catalog(_conn):
        return {**expected, "unknown_table": ["id:integer!", []]}

    monkeypatch.setattr(migrations, "catalog", unexpected_catalog)
    with pytest.raises(MigrationError, match="unexpected tables"):
        await migrations.adopt(None)
