"""Configuração global de testes."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Configuração pytest-asyncio
pytest_plugins = ("pytest_asyncio",)

# Garante src/ no path
_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "asyncio: mark test as async")


# Fixtures globais
@pytest.fixture(autouse=True)
def reset_services() -> None:
    """Reseta ServiceFactory entre testes."""
    from gxget.services import ServiceFactory
    ServiceFactory.reset()
    yield
    ServiceFactory.reset()


@pytest.fixture
def mock_settings() -> None:
    """Mock de configurações para testes."""
    from gxget.config import AppSettings, _settings
    original = _settings
    test_settings = AppSettings(
        log_level="DEBUG",
        local_player=True,
        video_clip_enabled=False,
    )
    import gxget.config as config_module
    config_module._settings = test_settings
    yield test_settings
    config_module._settings = original
