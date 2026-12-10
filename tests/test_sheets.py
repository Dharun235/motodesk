"""Sheets mirror: every write lands in its tab, and a fresh process restores from the tabs."""

import gspread

from motodesk import sheets, store


class FakeTab:
    def __init__(self):
        self.values = []

    def clear(self):
        self.values = []

    def update(self, values, value_input_option):
        self.values = values

    def get_all_records(self, numericise_ignore=()):
        head, *body = self.values or [[]]
        return [dict(zip(head, r, strict=True)) for r in body]


class FakeBook:
    def __init__(self):
        self.tabs = {}

    def worksheet(self, name):
        if name not in self.tabs:
            raise gspread.WorksheetNotFound(name)
        return self.tabs[name]

    def add_worksheet(self, name, rows, cols):
        self.tabs[name] = FakeTab()
        return self.tabs[name]


def test_writes_mirror_and_restore(monkeypatch):
    book = FakeBook()
    monkeypatch.setattr(sheets, "book", lambda: book)
    store.insert("callbacks", phone="+91", name="Amma", contact="+91", reason="service", preferred_time="evening")
    tab = book.tabs["callbacks"].values
    assert tab[0][:3] == ["id", "ts", "phone"] and tab[-1][3] == "Amma"

    store.DB.execute("DELETE FROM callbacks")  # a restarted free host starts with an empty database
    store.restore()
    assert store.rows("SELECT name FROM callbacks")[-1]["name"] == "Amma"

    store.execute("DELETE FROM callbacks WHERE name=?", "Amma")
    assert len(book.tabs["callbacks"].values) == 1  # header only


def test_sheet_id_from_link_or_id():
    sid = "1AbC-dEf_123"
    assert sheets.sheet_id(f"https://docs.google.com/spreadsheets/d/{sid}/edit#gid=0") == sid
    assert sheets.sheet_id(f" {sid} ") == sid


def test_unopenable_sheet_disables_sync_instead_of_crashing(monkeypatch):
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", '{"client_email": "x@y.iam.gserviceaccount.com"}')
    monkeypatch.setenv("SHEET_ID", "nope")
    sheets.book.cache_clear()
    assert sheets.book() is None
    sheets.book.cache_clear()
