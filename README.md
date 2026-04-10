# AnkiFlow

A full-stack spaced repetition flashcard app inspired by Anki — built with Flask and vanilla React.

![Python](https://img.shields.io/badge/Python-3.10+-blue?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.0-green?logo=flask)
![SQLite](https://img.shields.io/badge/SQLite-3-003B57?logo=sqlite)
![License](https://img.shields.io/badge/License-MIT-yellow)

## Features

- **Flip cards** — classic two-sided cards with 3D flip animation
- **Quiz mode** — multiple choice (4 options) with keyboard shortcuts
- **Typing mode** — type-in answers checked in real time
- **Random mode mixing** — the app randomly picks quiz or typing per question
- **Inversion** — 50% of test questions flip direction (translation → word)
- **Image support** — attach images to front/back of any card
- **SM-2 algorithm** — SuperMemo spaced repetition scheduling
- **Bulk import** — paste `word;translation` lists to import instantly
- **Test length slider** — choose 1× to 3× card count for longer practice
- **Progress reset** — restart learning for any deck without losing cards
- **Activity chart** — 7-day review heatmap on the dashboard
- **Dark UI** — custom dark theme, no framework dependencies

## Screenshots

> After launching, open `http://localhost:8080` in your browser.

## Quick Start

### Prerequisites

- Python 3.10+
- pip

### Installation

```bash
# Clone the repo
git clone https://github.com/YOUR_USERNAME/ankiflow.git
cd ankiflow

# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate    # macOS / Linux
# .venv\Scripts\activate     # Windows

# Install dependencies
pip install -r requirements.txt

# Run the server
python backend/app.py
```

Open **http://localhost:8080** in your browser. That's it — the frontend is served by Flask.

### Demo Data

On first launch the app seeds two demo decks (English → Russian, German → Russian) so you can try it immediately.

## Project Structure

```
ankiflow/
├── backend/
│   ├── app.py              # Flask application, API routes, SM-2 engine
│   └── uploads/            # User-uploaded images (auto-created)
├── frontend/
│   └── index.html          # Single-file React app (Babel in-browser)
├── requirements.txt
├── .gitignore
├── LICENSE
└── README.md
```

## API Reference

### Decks

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/decks` | List all decks |
| `POST` | `/api/decks` | Create a deck |
| `GET` | `/api/decks/:id` | Get deck details |
| `PUT` | `/api/decks/:id` | Update deck |
| `DELETE` | `/api/decks/:id` | Delete deck + all cards |
| `POST` | `/api/decks/:id/reset` | Reset all progress (keeps cards) |

### Cards

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/decks/:id/cards` | List cards in deck |
| `POST` | `/api/decks/:id/cards` | Create card(s) |
| `PUT` | `/api/cards/:id` | Update card (text + images) |
| `DELETE` | `/api/cards/:id` | Delete card |
| `POST` | `/api/decks/:id/import` | Bulk import from text |

### Study & Test

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/decks/:id/study` | Get due + new cards for flip study |
| `GET` | `/api/decks/:id/test?count=N` | Get test questions with options |
| `POST` | `/api/cards/:id/review` | Submit review result (quality 0-5) |

### Images

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/upload` | Upload image (multipart or base64) |
| `GET` | `/uploads/:filename` | Serve uploaded image |

### Stats

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/stats` | Global stats + 7-day activity |

## SM-2 Algorithm

The app implements the SuperMemo SM-2 spaced repetition algorithm:

- **Quality 0-2** — incorrect, card resets to interval = 1 day
- **Quality 3** — correct with difficulty
- **Quality 4** — correct with hesitation
- **Quality 5** — perfect recall

Intervals grow as: 1 day → 6 days → `interval × easiness_factor`

The easiness factor adjusts based on performance (minimum 1.3).

## Switching to MySQL

Replace the database URI in `backend/app.py`:

```python
# SQLite (default)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///ankiflow.db"

# MySQL via XAMPP
app.config["SQLALCHEMY_DATABASE_URI"] = "mysql+pymysql://root:@localhost/ankiflow"
```

Create the database first:

```sql
CREATE DATABASE ankiflow CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

## Tech Stack

- **Backend:** Python, Flask, Flask-SQLAlchemy, Flask-CORS
- **Database:** SQLite (MySQL-ready)
- **Frontend:** React 18 (CDN), Babel standalone, vanilla CSS
- **Algorithm:** SM-2 (SuperMemo 2)

## License

MIT — see [LICENSE](LICENSE) for details.
