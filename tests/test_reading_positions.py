"""Reading positions across a Kobo, a KOSync device and the web reader. Run: python -m unittest discover tests"""

import hashlib
import io
import os
import tempfile
import unittest
import zipfile

os.environ["DATA_DIR"] = tempfile.mkdtemp()

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

CHAPTERS = 3
PARAGRAPHS = 30


def make_kepub() -> bytes:
    def chapter(n: int) -> str:
        paragraphs = "".join(
            f'<p><span class="koboSpan" id="kobo.{p}.1">Chapter {n}, paragraph {p}: a sentence&nbsp;to find again.</span></p>'
            for p in range(1, PARAGRAPHS + 1)
        )
        return (
            '<?xml version="1.0"?><!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title>'
            f"</head><body>{paragraphs}</body></html>"
        )

    ids = range(1, CHAPTERS + 1)
    items = "".join(f'<item id="c{n}" href="c{n}.xhtml" media-type="application/xhtml+xml"/>' for n in ids)
    refs = "".join(f'<itemref idref="c{n}"/>' for n in ids)
    toc = "".join(f'<li><a href="c{n}.xhtml">Part {n}</a></li>' for n in ids)
    files = {
        "META-INF/container.xml": '<container><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>',
        "OEBPS/book.opf": '<package xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>Test</dc:title></metadata>'
        f'<manifest>{items}<item id="nav" href="nav.xhtml" properties="nav"/></manifest><spine>{refs}</spine></package>',
        "OEBPS/nav.xhtml": f'<html xmlns="http://www.w3.org/1999/xhtml"><body><nav><ol>{toc}</ol></nav></body></html>',
        **{f"OEBPS/c{n}.xhtml": chapter(n) for n in ids},
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return out.getvalue()


def sign_in(web: TestClient) -> None:
    account = {"username": "reader", "password": "secret"}
    if web.post("/api/auth/setup", json=account).status_code != 200:  # another test class has made the account
        web.post("/api/auth/login", json=account)


class ReadingPositions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = TestClient(app)
        cls.web.__enter__()
        cls.addClassCleanup(cls.web.__exit__, None, None, None)
        sign_in(cls.web)
        cls.kobo_url = cls.web.get("/api/setup-info").json()["kobo_api_endpoint"].replace("http://testserver", "")

    def setUp(self):
        added = self.web.post("/api/books/upload", files={"files": ("test.kepub.epub", make_kepub())}).json()["added"][0]
        self.addCleanup(self.web.delete, f"/api/books/{added['id']}?hard=true")
        self.url = f"/api/books/{added['id']}"
        self.uuid = added["uuid"]
        self.document = added["hashes"][0]["hash"]

    def kobo_reports(self, chapter: int, paragraph: int, status: str = "Reading"):
        bookmark = {
            "ProgressPercent": 1,
            "ContentSourceProgressPercent": 1,
            "Location": {"Source": f"OEBPS/c{chapter}.xhtml", "Type": "KoboSpan", "Value": f"kobo.{paragraph}.1"},
        }
        state = {"CurrentBookmark": bookmark, "StatusInfo": {"Status": status}}
        response = self.web.put(f"{self.kobo_url}/v1/library/{self.uuid}/state", json={"ReadingStates": [state]})
        self.assertEqual(response.status_code, 200)

    def web_saves(self, chapter: int, paragraph: int, base_rev: str, client: str = "web-firstbrowser", **extra):
        place = {"spine_index": chapter, "span": f"kobo.{paragraph}.1", "chapter_progress": 0.5, **extra}
        return self.web.put(f"{self.url}/position", json={**place, "base_rev": base_rev, "client_id": client})

    def position(self) -> dict:
        return self.web.get(f"{self.url}/position").json()

    def place(self) -> tuple:
        p = self.position()
        return p["spine_index"], p["span"], p["source"]

    def test_web_opens_where_the_kobo_stopped(self):
        self.kobo_reports(2, 10)
        self.assertEqual(self.place(), (2, "kobo.10.1", "kobo"))

    def test_web_position_reaches_kobo_and_kosync(self):
        self.assertEqual(self.web_saves(2, 20, self.position()["rev"]).status_code, 200)

        state = self.web.get(f"{self.kobo_url}/v1/library/{self.uuid}/state").json()[0]
        self.assertEqual(state["CurrentBookmark"]["Location"]["Source"], "OEBPS/c2.xhtml")
        self.assertEqual(state["CurrentBookmark"]["Location"]["Value"], "kobo.20.1")

        key = hashlib.md5(b"secret").hexdigest()
        headers = {"x-auth-user": "reader", "x-auth-key": key}
        progress = self.web.get(f"/kosync/syncs/progress/{self.document}", headers=headers).json()
        self.assertEqual(progress["progress"], "/body/DocFragment[2]/body/p[20]/text().0")

    def test_kobo_repeating_its_old_bookmark_keeps_the_newer_place(self):
        self.kobo_reports(1, 5)
        self.web_saves(3, 7, self.position()["rev"])
        self.kobo_reports(1, 5)
        self.assertEqual(self.place(), (3, "kobo.7.1", "web"))

    def test_reading_on_or_finishing_on_the_kobo_counts(self):
        self.kobo_reports(1, 5)
        self.web_saves(3, 7, self.position()["rev"])
        self.kobo_reports(1, 6)
        self.assertEqual(self.place(), (1, "kobo.6.1", "kobo"))

        self.web_saves(3, 7, self.position()["rev"])
        self.kobo_reports(1, 6, status="Finished")
        self.assertEqual(self.position()["source"], "kobo")

    def test_a_stale_browser_is_asked_instead_of_overwriting(self):
        opened_at = self.position()["rev"]
        self.kobo_reports(2, 10)
        answer = self.web_saves(1, 3, opened_at)
        self.assertEqual(answer.status_code, 409)
        self.assertEqual(answer.json()["position"]["span"], "kobo.10.1")
        self.assertEqual(self.web_saves(1, 3, answer.json()["position"]["rev"]).status_code, 200)

    def test_last_page_finishes_the_book(self):
        saved = self.web_saves(CHAPTERS, PARAGRAPHS, self.position()["rev"], finished=True).json()
        self.assertEqual(saved["percentage"], 1.0)

    def test_chapters_cannot_run_scripts_and_need_a_session(self):
        book = self.web.get(f"{self.url}/reader").json()
        self.assertEqual([t["label"] for t in book["toc"]], ["Part 1", "Part 2", "Part 3"])
        chapter = book["content_base"] + book["spine"][0]["href"]
        response = self.web.get(chapter)
        self.assertIn("application/xhtml+xml", response.headers["content-type"])
        self.assertIn("default-src 'none'", response.headers["content-security-policy"])
        self.assertNotIn("&nbsp;", response.text)
        self.assertEqual(TestClient(app).get(chapter).status_code, 401)


if __name__ == "__main__":
    unittest.main()
