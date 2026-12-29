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
    store.insert("calls", phone="+919800000001", temperature="hot", summary="x")
    tab = book.tabs["திரும்ப அழைக்க"].values
    assert tab[0][:3] == ["எண்", "பதிவு நேரம்", "அழைத்தவர்"] and tab[-1][3] == "Amma"
    assert book.tabs["அழைப்புகள்"].values[-1][2:7:4] == ["+919800000001", "அதிகம்"]

    store.DB.execute("DELETE FROM callbacks")  # a restarted free host starts with an empty database
    store.restore()
    assert store.rows("SELECT name FROM callbacks")[-1]["name"] == "Amma"
    assert store.rows("SELECT phone, temperature FROM calls")[-1] == {"phone": "+919800000001", "temperature": "hot"}  # the + survives, so memory and SMS still work

    store.execute("DELETE FROM callbacks WHERE name=?", "Amma")
    assert len(book.tabs["திரும்ப அழைக்க"].values) == 1  # header only


def test_old_english_tab_still_restores(monkeypatch):
    book = FakeBook()
    book.add_worksheet("waitlist", 1, 1).values = [["id", "ts", "phone", "name", "contact", "bike_id", "colour"],
                                                   ["7", "t", "+91", "Ravi", "+91", "nilavu-teal", "Grey"]]
    monkeypatch.setattr(sheets, "book", lambda: book)
    assert sheets.load("waitlist")[0]["name"] == "Ravi" and sheets.load("nothing") == []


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
