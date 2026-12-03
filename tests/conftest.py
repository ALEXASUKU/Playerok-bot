import pytest
from lib import orders
from tests.test_order_pipeline import engine

__all__ = ['engine']


@pytest.fixture(autouse=True)
def isolate_delivery_claims(tmp_path, monkeypatch):
    monkeypatch.setattr(orders, 'DATABASE', tmp_path / 'deliveries.sqlite3')
