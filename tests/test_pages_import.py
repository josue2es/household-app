"""Every page module imports cleanly (catches typos and broken imports in UI code)."""
import importlib

import pytest

PAGES = ["login_page", "tasks_page", "add_task_page", "manage_tasks_page", "days_off_page", "stats_page", "groceries_page",
         "review_page", "feedback_page", "users_page", "help_page", "health_page", "vitals_page",
         "shifts_page"]


@pytest.mark.parametrize("page", PAGES)
def test_page_imports(page):
    module = importlib.import_module(f"app.pages.{page}")
    assert callable(module.render)
