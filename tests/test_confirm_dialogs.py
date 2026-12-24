"""Questions are asked in the app's own dialog (ask() in app.js), never in the browser's (SOA-157)."""

import re
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
TEMPLATES = sorted((APP / "templates").rglob("*.html"))


def test_no_browser_dialogs():
    for path in [APP / "static" / "app.js", *TEMPLATES]:
        found = re.search(r"(?<![\w.])(?:window\.)?(?:confirm|alert|prompt)\(|hx-(?:confirm|prompt)", path.read_text())
        assert not found, f"{path.name} opens a browser dialog: {found.group(0)}"


def test_every_question_names_its_action():
    """The button that agrees says what it does ("Delete drop"), not just OK."""
    asked = 0
    for path in TEMPLATES:
        for tag in re.findall(r"<button\b[^>]*data-confirm=[^>]*>", path.read_text()):
            asked += 1
            assert re.search(r'data-confirm-ok="[^"]+"', tag), f"{path.name}: {tag}"
    assert asked >= 11


def test_pages_carry_the_dialog(admin_client):
    page = admin_client.get("/images").text
    assert page.count('<dialog class="ask" id="ask"') == 1
    assert 'aria-labelledby="ask-title"' in page and 'aria-describedby="ask-note ask-warn"' in page
