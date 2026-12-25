from app.modules.engine.adapters.base import StackAdapter
from app.modules.engine.adapters.node_web import NodeWebAdapter
from app.modules.engine.adapters.python_web import PythonWebAdapter

REGISTERED_ADAPTERS: tuple[StackAdapter, ...] = (PythonWebAdapter(), NodeWebAdapter())


def select_adapter(files: list[str]) -> StackAdapter | None:
    for adapter in REGISTERED_ADAPTERS:
        if adapter.matches(files):
            return adapter
    return None
