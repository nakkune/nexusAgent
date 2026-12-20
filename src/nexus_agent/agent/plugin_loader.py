from __future__ import annotations

from importlib import metadata

from nexus_agent.core.logging import get_logger
from nexus_agent.domain.interfaces import PluginHook

logger = get_logger(__name__)


def load_plugin_hooks() -> list[PluginHook]:
    """importlib.metadata entry_points(group='nexus_agent.plugins')에서 외부 PluginHook을 로드한다."""
    hooks: list[PluginHook] = []
    try:
        eps = metadata.entry_points(group="nexus_agent.plugins")
    except Exception:
        return hooks

    for ep in eps:
        try:
            loaded = ep.load()
            instance = loaded() if isinstance(loaded, type) else loaded
            if isinstance(instance, PluginHook):
                hooks.append(instance)
                logger.info("plugin_hook_loaded", plugin=ep.name)
        except Exception as exc:
            logger.warning("plugin_hook_load_failed", plugin=ep.name, error=str(exc))
    return hooks
