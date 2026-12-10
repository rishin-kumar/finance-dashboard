"""Entry file for NiceGUI's simulated-user tests (no window, no server)."""
from nicegui import ui

from finance_app.ui import register_pages

register_pages()
ui.run(storage_secret='test-secret', reload=False)
