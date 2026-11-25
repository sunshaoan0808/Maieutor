"""Owner guard integration for the external intake models."""
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.models import ConnectorConnection, ExternalEventInbox
from app.services.account_deletion import user_data_deletion_order
from app.services.account_export import sanitized_row


@pytest.mark.parametrize("model", [ConnectorConnection, ExternalEventInbox])
def test_ownerless_objects_are_rejected_before_sql_is_sent(model):
    with Session() as session:
        session.add(model())
        with pytest.raises(ValueError, match=rf"^{model.__name__}\.user_id is required$"):
            session.flush()


def test_account_erasure_orders_receipts_before_connections():
    order = [table.name for table in user_data_deletion_order()]
    assert order.index(ExternalEventInbox.__tablename__) < order.index(ConnectorConnection.__tablename__)


def test_account_export_redacts_receipt_internal_references():
    row = SimpleNamespace(_mapping={
        "id": "public-receipt-id",
        "lease_token": "private-lease",
        "payload_ref": "private-storage-reference",
    })
    assert sanitized_row(row, ExternalEventInbox.__tablename__) == {
        "id": "public-receipt-id",
        "lease_token": "***",
        "payload_ref": "***",
    }
