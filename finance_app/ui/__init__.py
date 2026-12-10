"""NiceGUI pages. Importing a module registers its ``@ui.page`` routes."""
import importlib
import sys

PAGE_MODULES = ('auth', 'sources', 'dashboard', 'spending', 'wealth', 'planning', 'overview', 'data')


def register_pages() -> None:
    """Register every page. Safe to call again after NiceGUI resets its routes (tests)."""
    for name in PAGE_MODULES:
        module = f'{__name__}.{name}'
        if module in sys.modules:
            importlib.reload(sys.modules[module])
        else:
            importlib.import_module(module)
