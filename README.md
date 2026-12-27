<div align="center">

# mimir.

**A self-hosted e-book library that remembers where you stopped, on every device**  
Read on a **Kobo** (stock firmware, no KOReader required), on a **CrossPoint / KOReader** device such as the Xteink X4, or **in the browser**. Each one opens at the last page you read on the others.

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?style=flat-square&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?style=flat-square&logo=docker&logoColor=white)](https://www.docker.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-f59e0b?style=flat-square)](LICENSE)

<br />

<img src="docs/screenshot.png" alt="The library: the book being read on top, the shelf below" width="880" />

<br /><br />

<img src="docs/reader.png" alt="The web reader showing two pages and a ruler of chapters" width="880" />

</div>

In Norse myth, Mímir keeps the well of wisdom and memory under the world tree. Odin gave an eye for one drink from it. This one only asks for an EPUB.

---

## Why `mimir`?

Reading across a **Kobo** (with its clean native Nickel UI) and an **ESP32 e-reader like Xteink X4** (running CrossPoint / KOSync) normally forces you into either installing KOReader on Kobo or manually juggling Calibre-Web plugins and broken percentage sync.

With `mimir`, you **drag and drop an `.epub` or `.kepub.epub` once**:
- The server automatically generates both **KEPUB** (`kepubify --no-add-dummy-titlepage`) and **EPUB**, extracts covers and metadata, and indexes spine geometry, visible-text `koboSpan` anchors, and KOReader partial-MD5 hashes.
- **Kobo** downloads KEPUBs and syncs reading progress natively with its built-in **1-tap Sync**.
- **X4 / CrossPoint / KOReader** downloads EPUBs over a compact **OPDS** feed and syncs progress via **KOSync**.
- **Any browser** opens the same book in a built-in reader, on a computer or a phone.
- Reading positions are translated **bidirectionally at paragraph granularity** (`CrossPoint XPath ↔ KoboSpan`).
- **Covers can be replaced** from the book's menu. The Kobo is offered the new one on its next Sync, and the EPUB for the X4 carries it inside. The text and the reading position stay as they were, and the original cover can come back.

---

## Device Compatibility Matrix

| Ecosystem | Delivery Protocol | Progress Sync | Auth | Position Granularity |
| :--- | :--- | :--- | :--- | :--- |
| **Kobo (Stock Nickel 4.38+)** | Kobo Sync API v1 (`KEPUB`) | Native `/v1/library/{uuid}/state` | Per-user 32-char token + OIDC stubs | Exact `KoboSpan` (`file.xhtml#kobo.X.Y`) |
| **Xteink X4 (CrossPoint 2.0+)** | Compact OPDS (`/o/{12-char}`) | KOSync (`/kosync`) | Token OPDS + KOSync credentials | Exact XPath (`/body/DocFragment[N]/...`) |
| **KOReader (Any Device)** | OPDS 1.2 (`/opds`) | KOSync (`/kosync`) | HTTP Basic / KOSync MD5 key | Exact XPath + percentage |
| **Web Browser** | Built-in reader (`/read/{id}`), EPUB / KEPUB download | Automatic while reading, manual % slider | `scrypt` + signed `HttpOnly` cookie | Exact `KoboSpan` |

---

## Architecture

```mermaid
flowchart LR
    Web["Web UI & Reader<br/>(Drag & Drop)"] <-->|Upload EPUB / KEPUB<br/>KoboSpan| App["mimir<br/>(FastAPI + SQLite WAL)"]
    App -->|kepubify + DOM Indexer| Store["EPUB + KEPUB<br/>Spine & KoboSpan Map"]
    Kobo["Kobo<br/>(Stock Nickel 4.38+)"] <-->|Kobo Sync API v1<br/>OIDC + KoboSpan| App
    X4["Xteink X4 / CrossPoint<br/>& KOReader"] <-->|Compact OPDS +<br/>KOSync XPath| App
```

### Bidirectional Position Translation (`app/epub_tools.py`)

Most cross-platform sync tools only pass coarse book percentages, which frequently lands readers several chapters off inside multi-chapter XHTML files. `mimir` solves this with three layers:

1. **Spine-Shift Reconciliation:** Cross-checks `DocFragment[N]` against cumulative book percentage so even pre-existing side-loaded EPUB and KEPUB editions with ±1/±2 spine offsets (e.g., `kepubify-titlepage-dummy.xhtml`) always resolve to the right chapter file.
2. **Visible-Character Offsets:** Measures `koboSpan` positions using stripped visible text length rather than raw HTML byte offsets (preventing embedded images or heavy markup from skewing chapter progress).
3. **DOM-Level XPath ↔ `KoboSpan` Mapping:** Walks the actual EPUB/KEPUB XHTML DOM on disk to match paragraphs between CrossPoint XPaths (`/body/DocFragment[4]/body/p[271]/text().0`) and Kobo anchors (`main-3.xhtml#kobo.275.1`).

### Web Reader (`/read/{id}`)

- One or two pages at a time, turned by click, swipe, wheel or keyboard. Font size, typeface and light / sepia / dark paper are adjustable.
- Pages turn like paper: the corner lifts, the leaf folds over and the next page is already printed on its back, with a rustle generated in the browser. Both can be switched off, and the effect is off by default for readers who ask for reduced motion.
- The ruler at the bottom has one segment per chapter, as wide as the chapter is long. Click it to jump, then go back with one click.
- Opens the **KEPUB**, so the browser reports the same `koboSpan` anchors a Kobo does and every position goes through the same translation to X4 / KOReader.
- Opens at the last position from any device. Only turning a page changes the position: opening, resizing and looking something up through the contents do not.
- Each save names the position it started from. If another device moved the book in the meantime, the server answers `409` and the reader asks which position to keep.
- Unsaved positions survive a lost connection (`localStorage`) and are sent when the connection returns.

A Kobo re-sends its own bookmark at the start of every sync, even if nobody read on it. The server remembers the last position the Kobo reported and ignores such repeats when another device has moved the book since.

---

## Security Highlights

- **Password Hashing:** `scrypt` (`n=16384, r=8, p=1`) with per-user random salt and constant-time verification (`hmac.compare_digest`).
- **Constant-Time Token Auth:** Strict hex validation and `hmac.compare_digest` for both Kobo and compact OPDS tokens (with 1-click token rotation in the Web UI).
- **Brute-Force & Abuse Controls:** Per-IP login rate limiting (`10` failed attempts / `5 min` → `429`), `100 MB` upload cap per file, and `HttpOnly` / `SameSite=Lax` / `Secure` session cookies.
- **Sandboxed Book Content:** Chapters are served with a `Content-Security-Policy` that blocks all scripts, forms and requests to other sites.
- **Hardened Headers:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` (`SAMEORIGIN` for chapters shown in the reader), and `Referrer-Policy: no-referrer` on all responses.

---

## Quick Start

```bash
git clone https://github.com/gokdenizinan/mimir.git
cd mimir
cp docker-compose.example.yml docker-compose.yml
docker compose up -d --build
```

Open `http://localhost:8000` (or your HTTPS reverse proxy URL) to complete one-time account setup and copy your device endpoints from **Cihazlar** (Devices). The interface is in Turkish.

<details>
<summary><b>Kobo Setup (Stock Nickel — no KOReader needed)</b></summary>

1. Connect your Kobo over USB and open `.kobo/Kobo/Kobo eReader.conf`.
2. Replace the `api_endpoint=` line under `[OneStoreServices]` with the line shown in the Web UI:
   ```ini
   api_endpoint=https://your-domain.example/kobo/<your-kobo-token>
   ```
3. Eject safely and tap **Sync** on your Kobo.

</details>

<details>
<summary><b>Xteink X4 / CrossPoint Setup</b></summary>

- **OPDS Server URL** *(uses the compact `/o/{12-char}` route to fit CrossPoint's 64-character URL field)*:
  ```text
  https://your-domain.example/o/<your-12-char-token>
  ```
- **KOReader Sync (KOSync):**
  - Server URL: `https://your-domain.example/kosync`
  - Username & Password: the account created during Web UI setup.

</details>

<details>
<summary><b>Reverse Proxy Example (Caddy Automatic HTTPS)</b></summary>

```caddyfile
books.example.com {
    reverse_proxy mimir:8000
}
```

</details>

---

## Project Structure

| File | Responsibility |
| :--- | :--- |
| `app/main.py` | FastAPI app, `scrypt` auth, login rate limiting, security headers, upload & library REST API |
| `app/session.py` | Signed session cookie shared by the web API and the reader |
| `app/reader.py` & `app/static/reader.html` | Web reader: chapter files, table of contents, position API with conflict detection |
| `app/kobo.py` | Kobo Stock Nickel Sync API v1, 4.38+ OIDC/OAuth stubs, cover resizing, `/state` sync |
| `app/kosync.py` | KOReader / CrossPoint KOSync server endpoints & unmatched book capture |
| `app/opds.py` | OPDS 1.2 Atom catalog (HTTP Basic `/opds` + compact token `/o/{token}`) |
| `app/epub_tools.py` | `kepubify` wrapper, partial-MD5 hashing, visible-text `koboSpan` indexer, DOM XPath ↔ `KoboSpan` translator |
| `app/library.py` & `app/db.py` | SQLite WAL schema, book ingestion, hash auto-matching, bidirectional progress state |
| `app/static/index.html` | Library page: current book, shelf, drag-and-drop upload, device setup (no dependencies, light and dark) |
| `app/static/page-turn.js` | Geometry of the turning leaf and the synthesised paper sound |
| `app/static/ui.css` & `app/static/ui.js` | Colours, type, icons and the chapter ruler shared by the library and the reader |
| `tests/` | Reading-position tests across Kobo, KOSync and the web reader |

Run the tests in the image, which already has every dependency:

```bash
docker compose run --rm --build -v "$PWD":/src:ro -w /src mimir python -m unittest discover tests
```

---

## License

MIT — see [LICENSE](LICENSE).
