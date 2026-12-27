from __future__ import annotations

import mimetypes
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from .db import db_conn
from .epub_tools import browser_css, browser_xhtml, cover_color, parse_toc
from .library import get_reader_position, get_spine_rows, update_progress_from_reader
from .session import require_user

router = APIRouter()

READER_PAGE = Path(__file__).resolve().parent / "static" / "reader.html"

# Part of every chapter URL. Raise it when browser_xhtml/browser_css change, because browsers cache the result.
CONTENT_VERSION = 1

# Books come from anywhere and are shown on the library's own origin, so nothing in them may run or phone home.
CONTENT_CSP = (
    "default-src 'none'; img-src 'self' data:; media-src 'self'; font-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
)
CONTENT_HEADERS = {"Content-Security-Policy": CONTENT_CSP, "X-Frame-Options": "SAMEORIGIN"}

MISSING_PAGE = "<!DOCTYPE html><html><body><p>Bu bölüm kitabın dosyasında bulunamadı.</p></body></html>"


class ReaderPosition(BaseModel):
    spine_index: int = Field(ge=1)
    span: str | None = Field(default=None, pattern=r"^kobo\.\d+\.\d+$")
    chapter_progress: float = Field(ge=0.0, le=1.0)
    finished: bool = False
    base_rev: str
    client_id: str = Field(pattern=r"^web-[a-z0-9]{8,32}$")


def _readable_book(conn, book_id: int) -> tuple[dict, Path]:
    """The book and the file to read. The KEPUB carries the sentence anchors all devices are synced by."""
    row = conn.execute("SELECT * FROM books WHERE id = ? AND archived = 0", (book_id,)).fetchone()
    if row:
        for column in ("kepub_path", "epub_path"):
            if row[column] and Path(row[column]).exists():
                return dict(row), Path(row[column])
    raise HTTPException(status_code=404, detail="Kitap bulunamadı")


@router.get("/read/{book_id}", response_class=HTMLResponse)
def reader_page(book_id: int):
    return FileResponse(
        READER_PAGE,
        media_type="text/html",
        headers={"Content-Security-Policy": "frame-src 'self'; object-src 'none'", "Cache-Control": "no-cache"},
    )


@router.get("/api/books/{book_id}/reader")
def api_reader_book(book_id: int, request: Request):
    require_user(request)
    with db_conn() as conn:
        book, path = _readable_book(conn, book_id)
        spine = [
            {"href": r["href"], "start": r["cum_start_pct"], "end": r["cum_end_pct"]}
            for r in get_spine_rows(conn, book_id)
        ]
        position = get_reader_position(conn, book_id)
    in_spine = {s["href"] for s in spine}
    return {
        "uuid": book["uuid"],
        "title": book["title"],
        "authors": book["authors"],
        "language": book["language"],
        "color": cover_color(Path(book["cover_path"])) if book["cover_path"] else None,
        "content_base": f"/api/books/{book_id}/content/{CONTENT_VERSION}/",
        "spine": spine,
        "toc": [t for t in parse_toc(path) if t["href"] in in_spine],
        "position": position,
    }


@router.get("/api/books/{book_id}/position")
def api_reader_position(book_id: int, request: Request):
    require_user(request)
    with db_conn() as conn:
        _readable_book(conn, book_id)
        return get_reader_position(conn, book_id)


@router.put("/api/books/{book_id}/position")
def api_reader_save_position(book_id: int, payload: ReaderPosition, request: Request):
    require_user(request)
    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")  # no device may move the book between the check and the write
        book, _ = _readable_book(conn, book_id)
        if payload.spine_index > book["spine_count"]:
            raise HTTPException(status_code=400, detail="Bölüm bulunamadı")
        current = get_reader_position(conn, book_id)
        if payload.base_rev != current["rev"] and current["client_id"] != payload.client_id:
            return JSONResponse(
                {"detail": "Kitap başka bir cihazda ilerlemiş.", "position": current}, status_code=409
            )
        return update_progress_from_reader(
            conn,
            book_id,
            spine_index=payload.spine_index,
            span=payload.span,
            chapter_progress=payload.chapter_progress,
            finished=payload.finished,
            client_id=payload.client_id,
        )


@router.get("/api/books/{book_id}/content/{version}/{path:path}")
def api_reader_content(book_id: int, version: int, path: str, request: Request):
    require_user(request)
    with db_conn() as conn:
        _, book_file = _readable_book(conn, book_id)
    try:
        with zipfile.ZipFile(book_file, "r") as zf:
            raw = zf.read(path)
    except KeyError:
        return HTMLResponse(MISSING_PAGE, status_code=404, headers=CONTENT_HEADERS)

    suffix = path.rsplit(".", 1)[-1].lower()
    if suffix in ("xhtml", "html", "htm", "xml"):
        raw, media_type = browser_xhtml(raw)
        media_type += "; charset=utf-8"
    elif suffix == "css":
        raw, media_type = browser_css(raw), "text/css; charset=utf-8"
    else:
        media_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
    return Response(
        raw,
        media_type=media_type,
        headers={**CONTENT_HEADERS, "Cache-Control": "private, max-age=31536000, immutable"},
    )
