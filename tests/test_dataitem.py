#!/usr/bin/env python3

"""Lightweight tests covering DataItem and DeleteCollectionRequest models."""

import pytest
from pydantic import ValidationError

from main import DataItem, DeleteCollectionRequest


def test_dataitem_requires_all_identifiers() -> None:
    item = DataItem(
        collection_name="Sample",
        collection_id="sample-id",
        container_name="demo-container",
        tenant_id="tenant-123",
        user_id="user-456",
    )

    assert item.collection_id == "sample-id"
    assert item.job_run_id is None


def test_dataitem_missing_user_id_raises() -> None:
    with pytest.raises(ValidationError):
        DataItem(
            collection_name="Sample",
            collection_id="sample-id",
            container_name="demo-container",
            tenant_id="tenant-123",
            user_id="",
        )


def test_delete_collection_request_defaults() -> None:
    request = DeleteCollectionRequest(
        collection_id="sample-id",
        tenant_id="tenant-123",
        user_id="user-456",
    )

    assert request.reason is None
    assert request.container_name is None
