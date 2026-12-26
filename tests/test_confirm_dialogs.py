"""Questions are asked in the app's own dialog (ask() in app.js), never in the browser's (SOA-157)."""

import re
from pathlib import Path

from .test_workflows import _upload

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


def test_template_editor_saves_in_the_background(admin_client):
    """The editor asks before unsaved changes are lost (data-ask-save), so a refused save must keep the page."""
    page = admin_client.get("/admin/templates/new").text
    assert re.search(r'<form[^>]*id="tplform"[^>]*data-ask-save="Save" autocomplete="off"', page)
    assert 'class="save-status small" role="status"' in page

    hx = {"HX-Request": "true"}
    r = admin_client.post("/admin/templates/new", data={"name": "Leave me"}, headers=hx)
    url = r.headers["HX-Redirect"]
    assert r.status_code == 204 and re.fullmatch(r"/admin/templates/\d+", url)
    assert "Template saved." in admin_client.get("/admin/templates").text  # wherever the person went next

    r = admin_client.post("/admin/templates/new", data={"name": "Leave me"}, headers=hx)
    assert r.status_code == 422 and "already taken" in r.text
    assert "already taken" not in admin_client.get("/admin/templates").text
    r = admin_client.post("/admin/templates/new", data={"name": "Leave me"})  # without JS
    assert "already taken" in r.text
    assert "Template saved." in admin_client.post(url, data={"name": "Leave me"}).text


def test_apply_page_saves_the_design_in_the_background(admin_client):
    img = _upload(admin_client, "leave_apply.png")
    page = admin_client.get(f"/images/{img}/apply").text
    assert re.search(r'<form[^>]*id="tplform" data-ask-save="Save to Images" autocomplete="off"', page)
    form = page[page.index('id="tplform"') :]
    assert 'class="save-status small" role="status"' in form[: form.index("</form>")]

    r = admin_client.post(f"/images/{img}/export", data={"action": "save"}, headers={"HX-Request": "true"})
    assert r.status_code == 204 and re.fullmatch(r"/images/\d+", r.headers["HX-Redirect"])
    assert "Saved as a new image" in admin_client.get("/images").text
