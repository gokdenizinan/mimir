"""Replacing a book's cover on the site, a Kobo and a KOSync device. Run: python -m unittest discover tests"""

import hashlib
import io
import re
import unittest
import zipfile

import test_reading_positions as positions  # also points the app at an empty data folder
from fastapi.testclient import TestClient
from PIL import Image

from app.db import BOOKS_DIR, db_conn
from app.main import app

KOSYNC = {"x-auth-user": "reader", "x-auth-key": hashlib.md5(b"secret").hexdigest()}
RED, GREEN, BLUE = (200, 20, 20), (20, 160, 40), (20, 40, 200)


def picture(color, size=(400, 600), form="JPEG", **save) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format=form, **save)
    return out.getvalue()


def color_of(data: bytes) -> str:
    red, green, blue = Image.open(io.BytesIO(data)).convert("RGB").resize((1, 1)).getpixel((0, 0))
    return max((red, "red"), (green, "green"), (blue, "blue"))[1]


def contents(epub: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(epub)) as zf:
        assert zf.testzip() is None
        return {name: zf.read(name) for name in zf.namelist()}


def make_book(item: str = "", meta: str = "", version: str = "2.0", **images: bytes) -> bytes:
    """The test book, with a manifest item, a meta element and images added to it."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        for name, data in contents(positions.make_kepub()).items():
            if name.endswith(".opf"):
                data = data.replace(b"</metadata>", meta.encode() + b"</metadata>")
                data = data.replace(b"</manifest>", item.encode() + b"</manifest>")
                data = data.replace(b"<package ", f'<package version="{version}" '.encode())
            zf.writestr(name, data)
        for name, data in images.items():
            zf.writestr(f"OEBPS/{name.replace('_', '.')}", data)
    return out.getvalue()


class Covers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = TestClient(app)
        cls.web.__enter__()
        cls.addClassCleanup(cls.web.__exit__, None, None, None)
        positions.sign_in(cls.web)
        setup = cls.web.get("/api/setup-info").json()
        cls.kobo_url = setup["kobo_api_endpoint"].replace("http://testserver", "")
        cls.opds_url = setup["x4_opds_token_url"].replace("http://testserver", "")

    def add(self, epub: bytes) -> dict:
        book = self.web.post("/api/books/upload", files={"files": ("test.kepub.epub", epub)}).json()["added"][0]
        self.addCleanup(self.web.delete, f"/api/books/{book['id']}?hard=true")
        self.url = f"/api/books/{book['id']}"
        return book

    def replace(self, image: bytes):
        return self.web.put(f"{self.url}/cover", files={"file": ("cover", image)})

    def x4_file(self) -> bytes:
        feed = self.web.get(self.opds_url).text
        link = re.search(r'acquisition" href="http://testserver([^"]+)"', feed).group(1)
        return self.web.get(link).content

    def x4_place(self, hashed: dict) -> dict:
        return self.web.get(f"/kosync/syncs/progress/{hashed['hash']}", headers=KOSYNC).json()

    def kobo_sync(self, token: str = "") -> tuple[list, str]:
        response = self.web.get(f"{self.kobo_url}/v1/library/sync", headers={"x-kobo-synctoken": token} if token else {})
        return response.json(), response.headers["x-kobo-synctoken"]

    def kobo_image(self, image_id: str):
        return self.web.get(f"{self.kobo_url}/{image_id}/300/450/false/image.jpg")

    def test_a_new_cover_reaches_every_device_and_keeps_the_place(self):
        original = make_book()
        book = self.add(original)
        self.assertFalse(book["has_cover"])
        place = {"spine_index": 2, "span": "kobo.20.1", "chapter_progress": 0.5, "client_id": "web-firstbrowser"}
        rev = self.web.get(f"{self.url}/position").json()["rev"]
        before = self.web.put(f"{self.url}/position", json={**place, "base_rev": rev}).json()
        x4_before = self.x4_place(book["hashes"][0])
        with db_conn() as conn:  # an older book: the Kobo compares whole seconds
            conn.execute("UPDATE books SET updated_at = '2020-01-01T00:00:00Z' WHERE id = ?", (book["id"],))
        _, token = self.kobo_sync()
        self.assertEqual(self.kobo_sync(token)[0], [])

        changed = self.replace(picture(BLUE)).json()

        self.assertEqual(color_of(self.web.get(f"{self.url}/cover.jpg").content), "blue")
        self.assertEqual(self.web.get(f"{self.url}/position").json(), before)

        answer, _ = self.kobo_sync(token)
        self.assertEqual([list(entry) for entry in answer], [["ChangedEntitlement"]])
        entitlement = answer[0]["ChangedEntitlement"]
        self.assertNotIn("ReadingState", entitlement)
        image_id = entitlement["BookMetadata"]["CoverImageId"]
        self.assertNotEqual(image_id, book["uuid"])
        self.assertEqual(color_of(self.kobo_image(image_id).content), "blue")
        self.assertEqual(self.kobo_image(book["uuid"]).status_code, 404)
        self.assertEqual(self.web.get(f"{self.url}/download/kepub").content, original)

        old, new = contents(original), contents(self.x4_file())
        self.assertEqual(color_of(new.pop("OEBPS/mimir-cover.jpg")), "blue")
        self.assertEqual(list(old), list(new))
        self.assertEqual([name for name in old if old[name] != new[name]], ["OEBPS/book.opf"])
        spine = re.compile(rb"<spine>.*</spine>")
        self.assertEqual(spine.findall(old["OEBPS/book.opf"]), spine.findall(new["OEBPS/book.opf"]))
        self.assertEqual({h["hash"] for h in book["hashes"]} - {h["hash"] for h in changed["hashes"]}, set())
        self.assertEqual(len(changed["hashes"]), len(book["hashes"]) + 1)
        for hashed in changed["hashes"]:
            self.assertEqual({**self.x4_place(hashed), "document": ""}, {**x4_before, "document": ""})

    def test_the_x4_can_write_with_the_new_file(self):
        self.add(make_book())
        self.replace(picture(BLUE))
        partial = partial_md5(self.x4_file())
        report = {"document": partial, "progress": "/body/DocFragment[3]/body/p[4]/text().0", "percentage": 0.7, "device": "X4"}
        self.assertEqual(self.web.put("/kosync/syncs/progress", json=report, headers=KOSYNC).status_code, 200)
        place = self.web.get(f"{self.url}/position").json()
        self.assertEqual((place["spine_index"], place["span"]), (3, "kobo.4.1"))

    def test_the_books_own_cover_comes_back(self):
        original = make_book('<item id="art" href="art.jpg" media-type="image/jpeg" properties="cover-image"/>', art_jpg=picture(RED))
        book = self.add(original)
        self.assertTrue(book["has_original_cover"])
        self.assertNotEqual(self.replace(picture(GREEN)).json()["color"], book["color"])
        self.assertEqual(color_of(contents(self.x4_file())["OEBPS/art.jpg"]), "green")

        restored = self.web.delete(f"{self.url}/cover").json()
        self.assertEqual((restored["cover_id"], restored["color"]), ("", book["color"]))
        self.assertEqual(color_of(self.web.get(f"{self.url}/cover.jpg").content), "red")
        self.assertEqual(color_of(self.kobo_image(book["uuid"]).content), "red")
        self.assertEqual(self.x4_file(), original)

    def test_a_book_without_a_cover_can_go_back_to_none(self):
        original = make_book()
        self.add(original)
        self.replace(picture(BLUE))
        restored = self.web.delete(f"{self.url}/cover").json()
        self.assertFalse(restored["has_cover"])
        self.assertEqual(self.web.get(f"{self.url}/cover.jpg").status_code, 404)
        self.assertEqual(self.x4_file(), original)

    def test_every_way_a_book_declares_its_cover(self):
        svg = '<item id="cover" href="cover.svg" media-type="image/svg+xml" properties="cover-image"/>'
        books = {
            "png": make_book('<item id="c" href="c.png" media-type="image/png"/>', '<meta name="cover" content="c"/>', c_png=picture(RED, form="PNG")),
            "missing file": make_book('<item id="c" href="c.jpg" media-type="image/jpeg"/>', '<meta content="c" name="cover"/>'),
            "dangling id": make_book(meta='<meta name="cover" content="gone"></meta>'),
            "svg, EPUB 3": make_book(svg, version="3.0", cover_svg=b"<svg/>"),
        }
        for name, epub in books.items():
            with self.subTest(name):
                self.add(epub)
                self.assertEqual(self.replace(picture(BLUE)).status_code, 200)
                again = self.web.post("/api/books/upload", files={"files": ("again.kepub.epub", self.x4_file())}).json()["added"][0]
                self.assertEqual(color_of(self.web.get(f"/api/books/{again['id']}/cover.jpg").content), "blue")
                opf = contents(self.x4_file())["OEBPS/book.opf"]
                self.assertLessEqual(opf.count(b'name="cover"'), 1)
                self.assertLessEqual(opf.count(b"cover-image"), 1)
                self.web.delete(f"/api/books/{again['id']}?hard=true")
                self.web.delete(f"{self.url}?hard=true")

    def test_a_second_cover_replaces_the_first(self):
        self.add(make_book())
        first = self.replace(picture(BLUE)).json()
        second = self.replace(picture(GREEN)).json()
        self.assertEqual(color_of(self.web.get(f"{self.url}/cover.jpg").content), "green")
        self.assertEqual(self.kobo_image(first["cover_id"]).status_code, 404)
        self.assertLessEqual({h["hash"] for h in first["hashes"]}, {h["hash"] for h in second["hashes"]})
        files = {p.name for p in (BOOKS_DIR / second["uuid"]).iterdir()}
        self.assertEqual(files, {"book.epub", "book.kepub.epub", f"cover-{second['cover_id']}.jpg", f"book-{second['cover_id']}.epub"})

    def test_pictures_become_upright_book_covers(self):
        self.add(make_book())
        exif = Image.Exif()
        exif[0x0112] = 6  # taken with the phone on its side
        clear = io.BytesIO()
        Image.new("RGBA", (200, 300), (0, 0, 0, 0)).save(clear, format="PNG")
        for name, image, size in (
            ("turned", picture(RED, (600, 400), exif=exif), (400, 600)),
            ("square", picture(RED, (900, 900)), (600, 900)),
            ("huge", picture(RED, (4000, 6000)), (1200, 1800)),
            ("see-through", clear.getvalue(), (200, 300)),
        ):
            with self.subTest(name):
                self.assertEqual(self.replace(image).status_code, 200)
                cover = Image.open(io.BytesIO(self.web.get(f"{self.url}/cover.jpg").content))
                self.assertEqual((cover.size, cover.mode, cover.format), (size, "RGB", "JPEG"))
        self.assertEqual(cover.getpixel((9, 9)), (255, 255, 255))

    def test_other_files_are_refused_and_change_nothing(self):
        original = make_book()
        book = self.add(original)
        for image in (b"", b"not a picture", picture(RED)[:300], original):
            self.assertEqual(self.replace(image).status_code, 400)
        self.assertEqual(self.replace(b"x" * (20 * 1024 * 1024 + 1)).status_code, 413)
        now = self.web.get("/api/books").json()["books"][0]
        self.assertEqual((now["cover_id"], now["updated_at"], now["hashes"]), ("", book["updated_at"], book["hashes"]))
        self.assertEqual(TestClient(app).put(f"{self.url}/cover", files={"file": ("c", picture(RED))}).status_code, 401)
        self.assertEqual(self.web.put("/api/books/999/cover", files={"file": ("c", picture(RED))}).status_code, 404)


def partial_md5(data: bytes) -> str:
    """The hash KOReader and the X4 know a file by."""
    offsets = [0] + [1024 << (2 * i) for i in range(11)]
    return hashlib.md5(b"".join(data[at : at + 1024] for at in offsets)).hexdigest()


if __name__ == "__main__":
    unittest.main()
