import importlib.util
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest


_SPEC = importlib.util.spec_from_file_location(
    "cleanup_apps_script",
    Path(__file__).parents[2] / "scripts" / "cleanup-apps.py",
)
assert _SPEC is not None and _SPEC.loader is not None
cleanup_apps = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = cleanup_apps
_SPEC.loader.exec_module(cleanup_apps)


@pytest.mark.parametrize(
    "outputs",
    [
        {"installed_apps": None},
        {},
        {"installed_apps": {}},
        {"installed_apps": {"app_list": None}},
        {"installed_apps": {"app_list": []}},
    ],
)
async def test_get_installed_apps_from_outputs_empty(outputs: dict[str, Any]) -> None:
    api_client = AsyncMock()
    api_client.get_outputs.return_value = outputs

    apps = await cleanup_apps.get_installed_apps_from_outputs(api_client, uuid4())

    assert apps == []


async def test_get_installed_apps_from_outputs_returns_app_list() -> None:
    app_list = [{"app_id": str(uuid4()), "app_name": "postgres"}]
    api_client = AsyncMock()
    api_client.get_outputs.return_value = {"installed_apps": {"app_list": app_list}}

    apps = await cleanup_apps.get_installed_apps_from_outputs(api_client, uuid4())

    assert apps == app_list
