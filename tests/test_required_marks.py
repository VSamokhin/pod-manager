"""Mandatory fields carry an asterisk in every form that has more than one field."""

from html.parser import HTMLParser

import pytest

from app.main import app

from .client import TestClient

PAGES = [
    "/images",
    "/drops",
    "/account",
    "/admin/states",
    "/admin/goods",
    "/admin/tags",
    "/admin/users",
    "/admin/templates",
    "/admin/templates/new",
]


class Forms(HTMLParser):
    """Collects each form's visible fields and whether each one's label (or table heading) is marked."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[list[dict]] = []
        self.marked_ids: set[str] = set()
        self._form: list[dict] | None = None
        self._label: dict | None = None
        self._in_head = self._head_marked = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "thead":
            self._in_head, self._head_marked = True, False
        elif tag == "form":
            self._form = []
            self.forms.append(self._form)
        elif tag == "label":
            self._label = {"for": a.get("for"), "marked": False}
        elif tag == "span" and a.get("class") == "req":
            if self._label is not None:
                self._label["marked"] = True
                if self._label["for"]:
                    self.marked_ids.add(self._label["for"])
            elif self._in_head:
                self._head_marked = True
        elif tag in ("input", "select", "textarea") and self._form is not None and a.get("type") != "hidden":
            marked = self._label["marked"] if self._label else self._head_marked or a.get("id") in self.marked_ids
            self._form.append({"name": a.get("name"), "required": "required" in a, "marked": marked})

    def handle_endtag(self, tag):
        if tag == "table":
            self._head_marked = False
        elif tag == "thead":
            self._in_head = False
        elif tag == "form":
            self._form = None
        elif tag == "label":
            self._label = None


def check(html: str) -> int:
    """Returns how many mandatory fields were checked."""
    parser = Forms()
    parser.feed(html)
    seen = 0
    for fields in parser.forms:
        for field in fields:
            if field["required"]:
                assert field["marked"] == (len(fields) > 1), field
                seen += 1
    return seen


@pytest.mark.parametrize("path", PAGES)
def test_mandatory_fields_are_marked(admin_client, path):
    r = admin_client.get(path)
    assert r.status_code == 200
    assert check(r.text) >= 1


def test_drop_details_mark_the_name(admin_client):
    r = admin_client.post("/drops", data={"name": "Marked"})
    assert check(r.text) == 1


def test_login_marks_both_fields():
    with TestClient(app) as c:
        assert check(c.get("/login").text) == 2


def test_optional_fields_are_not_marked(admin_client):
    html = admin_client.get("/drops").text
    assert html.count('class="req"') == 1
