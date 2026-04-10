"""
AnkiFlow — Spaced Repetition Flashcard Engine

A Flask-based REST API implementing the SM-2 algorithm for intelligent
flashcard scheduling. Supports image attachments, multiple study modes
(flip, quiz, typing), card inversion, and configurable test length.

Usage:
    python app.py

The server starts on http://localhost:8080 and serves both the API
and the frontend (index.html from ../frontend/).
"""

import os
import json
import random
import base64
import uuid
from datetime import datetime, timedelta

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy


# ============================================================================
#  Application Setup
# ============================================================================

app = Flask(__name__)
CORS(app)

# Resolve paths relative to this file
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
FRONTEND_DIR = os.path.join(BASE_DIR, "..", "frontend")

os.makedirs(UPLOAD_DIR, exist_ok=True)

# Database — SQLite by default; swap the URI for MySQL/XAMPP if needed
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///ankiflow.db"
# app.config["SQLALCHEMY_DATABASE_URI"] = "mysql+pymysql://root:@localhost/ankiflow"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB upload limit

db = SQLAlchemy(app)


# ============================================================================
#  Models
# ============================================================================

class Deck(db.Model):
    """
    A named collection of flashcards.

    Each deck tracks aggregate stats (total, due, new) derived from its
    child cards at query time — no denormalized counters to maintain.
    """
    __tablename__ = "decks"

    id          = db.Column(db.Integer, primary_key=True)
    name        = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    color       = db.Column(db.String(7), default="#6366f1")
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at  = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    cards = db.relationship("Card", backref="deck", cascade="all, delete-orphan", lazy=True)

    def to_dict(self):
        total = len(self.cards)
        now = datetime.utcnow()
        due = sum(1 for c in self.cards if c.next_review <= now and c.repetitions > 0)
        new_count = sum(1 for c in self.cards if c.repetitions == 0)
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "color": self.color,
            "created_at": self.created_at.isoformat(),
            "stats": {
                "total": total,
                "due": due,
                "new": new_count,
                "learning": total - new_count,
            },
        }


class Card(db.Model):
    """
    A two-sided flashcard with SM-2 scheduling metadata.

    Fields:
        front / back     — text content for each side
        image_front/back — relative URL to an uploaded image (optional)
        easiness         — SM-2 easiness factor (min 1.3)
        interval         — current review interval in days
        repetitions      — consecutive correct answers
        next_review      — earliest datetime the card is due
    """
    __tablename__ = "cards"

    id           = db.Column(db.Integer, primary_key=True)
    deck_id      = db.Column(db.Integer, db.ForeignKey("decks.id"), nullable=False)
    front        = db.Column(db.Text, nullable=False)
    back         = db.Column(db.Text, nullable=False)
    hint         = db.Column(db.Text, default="")
    tags         = db.Column(db.Text, default="")        # JSON array stored as text
    image_front  = db.Column(db.Text, default="")
    image_back   = db.Column(db.Text, default="")

    # SM-2 scheduling state
    easiness     = db.Column(db.Float, default=2.5)
    interval     = db.Column(db.Integer, default=0)
    repetitions  = db.Column(db.Integer, default=0)
    next_review  = db.Column(db.DateTime, default=datetime.utcnow)

    # Lifetime stats
    total_reviews = db.Column(db.Integer, default=0)
    correct_count = db.Column(db.Integer, default=0)
    created_at    = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "deck_id": self.deck_id,
            "front": self.front,
            "back": self.back,
            "hint": self.hint,
            "tags": json.loads(self.tags) if self.tags else [],
            "image_front": self.image_front or "",
            "image_back": self.image_back or "",
            "easiness": round(self.easiness, 2),
            "interval": self.interval,
            "repetitions": self.repetitions,
            "next_review": self.next_review.isoformat(),
            "total_reviews": self.total_reviews,
            "correct_count": self.correct_count,
            "accuracy": (
                round(self.correct_count / self.total_reviews * 100, 1)
                if self.total_reviews > 0 else 0
            ),
            "created_at": self.created_at.isoformat(),
        }

    def review(self, quality: int):
        """
        Apply the SM-2 algorithm after a review.

        Args:
            quality: Integer 0–5 rating of recall quality.
                0 = complete blackout
                1 = wrong, but recognized after reveal
                2 = wrong, but answer felt familiar
                3 = correct with significant difficulty
                4 = correct with slight hesitation
                5 = perfect instant recall
        """
        self.total_reviews += 1
        if quality >= 3:
            self.correct_count += 1

        # Update easiness factor (never drops below 1.3)
        self.easiness = max(
            1.3,
            self.easiness + 0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)
        )

        if quality < 3:
            # Failed — reset to beginning
            self.repetitions = 0
            self.interval = 1
        else:
            # Passed — advance interval
            if self.repetitions == 0:
                self.interval = 1
            elif self.repetitions == 1:
                self.interval = 6
            else:
                self.interval = round(self.interval * self.easiness)
            self.repetitions += 1

        self.next_review = datetime.utcnow() + timedelta(days=self.interval)

    def reset_progress(self):
        """Reset all SM-2 state to factory defaults (card content is preserved)."""
        self.easiness = 2.5
        self.interval = 0
        self.repetitions = 0
        self.next_review = datetime.utcnow()
        self.total_reviews = 0
        self.correct_count = 0


class ReviewLog(db.Model):
    """
    Immutable log of every review event. Used for analytics
    (daily activity chart, accuracy trends) and audit.
    """
    __tablename__ = "review_logs"

    id          = db.Column(db.Integer, primary_key=True)
    card_id     = db.Column(db.Integer, db.ForeignKey("cards.id"), nullable=False)
    quality     = db.Column(db.Integer, nullable=False)
    mode        = db.Column(db.String(20), default="flip")   # flip | quiz | typing
    inverted    = db.Column(db.Boolean, default=False)
    reviewed_at = db.Column(db.DateTime, default=datetime.utcnow)


# ============================================================================
#  Static File Serving (Frontend + Uploads)
# ============================================================================

@app.route("/")
def serve_index():
    """Serve the single-page React frontend."""
    return send_from_directory(FRONTEND_DIR, "index.html")

@app.route("/uploads/<path:filename>")
def serve_upload(filename):
    """Serve user-uploaded images."""
    return send_from_directory(UPLOAD_DIR, filename)


# ============================================================================
#  Image Upload API
# ============================================================================

@app.route("/api/upload", methods=["POST"])
def upload_image():
    """
    Accept an image via multipart form-data (field: 'file')
    or JSON body (field: 'image' as base64 data-URI).

    Returns:
        {"url": "/uploads/<filename>"}
    """
    # Multipart file upload (preferred)
    if "file" in request.files:
        file = request.files["file"]
        if not file.filename:
            return jsonify({"error": "Empty filename"}), 400
        ext = file.filename.rsplit(".", 1)[-1].lower()
        if ext not in ("png", "jpg", "jpeg", "gif", "webp"):
            return jsonify({"error": "Unsupported format. Use PNG, JPG, GIF, or WebP."}), 400
        filename = f"{uuid.uuid4().hex}.{ext}"
        file.save(os.path.join(UPLOAD_DIR, filename))
        return jsonify({"url": f"/uploads/{filename}"}), 201

    # Base64 JSON upload (fallback)
    if request.is_json:
        data = request.json
        b64 = data.get("image", "")
        if "," in b64:
            _, b64 = b64.split(",", 1)
        ext = "jpg" if "jpeg" in data.get("mime", "") else "png"
        filename = f"{uuid.uuid4().hex}.{ext}"
        with open(os.path.join(UPLOAD_DIR, filename), "wb") as f:
            f.write(base64.b64decode(b64))
        return jsonify({"url": f"/uploads/{filename}"}), 201

    return jsonify({"error": "No file or image data provided"}), 400


# ============================================================================
#  Deck CRUD
# ============================================================================

@app.route("/api/decks", methods=["GET"])
def list_decks():
    """Return all decks with computed stats."""
    return jsonify([d.to_dict() for d in Deck.query.order_by(Deck.created_at.desc()).all()])


@app.route("/api/decks", methods=["POST"])
def create_deck():
    """Create a new deck. Body: {name, description?, color?}"""
    d = request.json
    deck = Deck(
        name=d["name"],
        description=d.get("description", ""),
        color=d.get("color", "#6366f1"),
    )
    db.session.add(deck)
    db.session.commit()
    return jsonify(deck.to_dict()), 201


@app.route("/api/decks/<int:deck_id>", methods=["GET"])
def get_deck(deck_id):
    return jsonify(Deck.query.get_or_404(deck_id).to_dict())


@app.route("/api/decks/<int:deck_id>", methods=["PUT"])
def update_deck(deck_id):
    """Update deck metadata. Body: {name?, description?, color?}"""
    deck = Deck.query.get_or_404(deck_id)
    d = request.json
    deck.name = d.get("name", deck.name)
    deck.description = d.get("description", deck.description)
    deck.color = d.get("color", deck.color)
    db.session.commit()
    return jsonify(deck.to_dict())


@app.route("/api/decks/<int:deck_id>", methods=["DELETE"])
def delete_deck(deck_id):
    """Delete a deck and all its cards (cascade)."""
    db.session.delete(Deck.query.get_or_404(deck_id))
    db.session.commit()
    return jsonify({"message": "Deck deleted"}), 200


@app.route("/api/decks/<int:deck_id>/reset", methods=["POST"])
def reset_deck(deck_id):
    """
    Reset SM-2 progress for every card in the deck.
    Cards and their content are preserved; only scheduling
    state and review logs are cleared.
    """
    deck = Deck.query.get_or_404(deck_id)
    card_ids = [c.id for c in deck.cards]

    for card in deck.cards:
        card.reset_progress()

    if card_ids:
        ReviewLog.query.filter(ReviewLog.card_id.in_(card_ids)).delete(synchronize_session=False)

    db.session.commit()
    return jsonify({"message": "Progress reset", "cards_reset": len(deck.cards)}), 200


# ============================================================================
#  Card CRUD
# ============================================================================

@app.route("/api/decks/<int:deck_id>/cards", methods=["GET"])
def list_cards(deck_id):
    """Return all cards in a deck, newest first."""
    Deck.query.get_or_404(deck_id)
    cards = Card.query.filter_by(deck_id=deck_id).order_by(Card.created_at.desc()).all()
    return jsonify([c.to_dict() for c in cards])


@app.route("/api/decks/<int:deck_id>/cards", methods=["POST"])
def create_cards(deck_id):
    """
    Create one or more cards. Accepts a single object or an array.
    Body per card: {front, back, hint?, tags?, image_front?, image_back?}
    """
    Deck.query.get_or_404(deck_id)
    data = request.json
    items = data if isinstance(data, list) else [data]

    created = []
    for item in items:
        card = Card(
            deck_id=deck_id,
            front=item["front"],
            back=item["back"],
            hint=item.get("hint", ""),
            tags=json.dumps(item.get("tags", []), ensure_ascii=False),
            image_front=item.get("image_front", ""),
            image_back=item.get("image_back", ""),
        )
        db.session.add(card)
        created.append(card)

    db.session.commit()
    return jsonify([c.to_dict() for c in created]), 201


@app.route("/api/cards/<int:card_id>", methods=["PUT"])
def update_card(card_id):
    """
    Update any card field: text, hint, tags, or images.
    Only provided fields are overwritten.
    """
    card = Card.query.get_or_404(card_id)
    d = request.json

    card.front       = d.get("front", card.front)
    card.back        = d.get("back", card.back)
    card.hint        = d.get("hint", card.hint)
    card.image_front = d.get("image_front", card.image_front)
    card.image_back  = d.get("image_back", card.image_back)

    if "tags" in d:
        card.tags = json.dumps(d["tags"], ensure_ascii=False)

    db.session.commit()
    return jsonify(card.to_dict())


@app.route("/api/cards/<int:card_id>", methods=["DELETE"])
def delete_card(card_id):
    db.session.delete(Card.query.get_or_404(card_id))
    db.session.commit()
    return jsonify({"message": "Card deleted"}), 200


# ============================================================================
#  Study & Test Endpoints
# ============================================================================

@app.route("/api/decks/<int:deck_id>/study", methods=["GET"])
def get_study_cards(deck_id):
    """
    Fetch cards due for review + unseen cards (capped at 20).
    Used by the flip-card study mode.
    """
    Deck.query.get_or_404(deck_id)
    now = datetime.utcnow()

    due_cards = Card.query.filter(
        Card.deck_id == deck_id,
        Card.next_review <= now,
        Card.repetitions > 0,
    ).all()

    new_cards = Card.query.filter(
        Card.deck_id == deck_id,
        Card.repetitions == 0,
    ).limit(10).all()

    pool = due_cards + new_cards
    random.shuffle(pool)

    return jsonify({
        "cards": [c.to_dict() for c in pool[:20]],
        "total_due": len(due_cards),
        "total_new": len(new_cards),
    })


@app.route("/api/decks/<int:deck_id>/test", methods=["GET"])
def get_test_cards(deck_id):
    """
    Generate a test session with randomized mode, inversion, and distractors.

    Query params:
        count — number of questions (default: deck size, max: 3× deck size).
                When count > deck size, cards repeat in shuffled order.

    Each question includes:
        mode           — "quiz" (60% chance) or "typing" (40%)
        inverted       — whether the question shows back→front (50% chance)
        options        — 4 shuffled choices (for quiz mode)
        correct_answer — the correct option text
    """
    Deck.query.get_or_404(deck_id)
    all_cards = Card.query.filter_by(deck_id=deck_id).all()

    if len(all_cards) < 2:
        return jsonify({"error": "Need at least 2 cards for a test", "cards": [], "total": 0})

    count = request.args.get("count", len(all_cards), type=int)
    count = max(1, min(count, len(all_cards) * 3))

    # Build question pool (repeat cards in shuffled batches if count > deck size)
    pool = []
    while len(pool) < count:
        batch = list(all_cards)
        random.shuffle(batch)
        pool.extend(batch)
    pool = pool[:count]

    result = []
    for card in pool:
        inverted = random.random() < 0.5          # 50% inversion
        mode = "quiz" if random.random() < 0.6 else "typing"  # 60/40 split

        # Pick 3 random distractors from other cards
        others = [c for c in all_cards if c.id != card.id]
        random.shuffle(others)
        distractors = others[:3]

        if inverted:
            correct_answer = card.front
            question = card.back
            question_image = card.image_back
            options = [correct_answer] + [d.front for d in distractors]
        else:
            correct_answer = card.back
            question = card.front
            question_image = card.image_front
            options = [correct_answer] + [d.back for d in distractors]

        random.shuffle(options)

        result.append({
            "card": card.to_dict(),
            "inverted": inverted,
            "mode": mode,
            "question": question,
            "question_image": question_image or "",
            "correct_answer": correct_answer,
            "options": options,
        })

    return jsonify({"cards": result, "total": len(result)})


@app.route("/api/cards/<int:card_id>/review", methods=["POST"])
def review_card(card_id):
    """
    Submit a review result.
    Body: {quality: 0-5, mode?: "flip"|"quiz"|"typing", inverted?: bool}
    """
    card = Card.query.get_or_404(card_id)
    d = request.json
    quality = d.get("quality", 0)

    if not 0 <= quality <= 5:
        return jsonify({"error": "Quality must be an integer between 0 and 5"}), 400

    card.review(quality)

    log = ReviewLog(
        card_id=card.id,
        quality=quality,
        mode=d.get("mode", "flip"),
        inverted=d.get("inverted", False),
    )
    db.session.add(log)
    db.session.commit()

    return jsonify(card.to_dict())


# ============================================================================
#  Stats & Import
# ============================================================================

@app.route("/api/stats", methods=["GET"])
def get_stats():
    """Global statistics: total cards, total reviews, today's count, 7-day chart."""
    total_cards = Card.query.count()
    total_reviews = ReviewLog.query.count()
    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    reviews_today = ReviewLog.query.filter(ReviewLog.reviewed_at >= today).count()

    daily_stats = []
    for i in range(6, -1, -1):
        day_start = today - timedelta(days=i)
        day_end = day_start + timedelta(days=1)
        count = ReviewLog.query.filter(
            ReviewLog.reviewed_at >= day_start,
            ReviewLog.reviewed_at < day_end,
        ).count()
        daily_stats.append({"date": day_start.strftime("%Y-%m-%d"), "reviews": count})

    return jsonify({
        "total_cards": total_cards,
        "total_reviews": total_reviews,
        "reviews_today": reviews_today,
        "daily_stats": daily_stats,
    })


@app.route("/api/decks/<int:deck_id>/import", methods=["POST"])
def import_cards(deck_id):
    """
    Bulk-import cards from plain text.
    Body: {text: "word;translation\\n...", separator?: ";"}
    """
    Deck.query.get_or_404(deck_id)
    d = request.json
    text = d.get("text", "")
    separator = d.get("separator", ";")

    created = []
    for line in text.strip().split("\n"):
        line = line.strip()
        if not line or separator not in line:
            continue
        parts = line.split(separator, 1)
        card = Card(deck_id=deck_id, front=parts[0].strip(), back=parts[1].strip())
        db.session.add(card)
        created.append(card)

    db.session.commit()
    return jsonify({"imported": len(created), "cards": [c.to_dict() for c in created]}), 201


# ============================================================================
#  Seed Data
# ============================================================================

def seed_demo_data():
    """Populate the database with demo decks on first run."""
    if Deck.query.count() > 0:
        return

    demo_decks = [
        {
            "name": "English → Russian",
            "description": "Core English vocabulary",
            "color": "#6366f1",
            "cards": [
                ("apple", "яблоко"), ("book", "книга"), ("cat", "кот"),
                ("dream", "мечта"), ("earth", "земля"), ("fire", "огонь"),
                ("house", "дом"), ("ocean", "океан"), ("mountain", "гора"),
                ("river", "река"), ("storm", "буря"), ("time", "время"),
            ],
        },
        {
            "name": "German → Russian",
            "description": "Basic German words",
            "color": "#ec4899",
            "cards": [
                ("Haus", "дом"), ("Baum", "дерево"), ("Wasser", "вода"),
                ("Liebe", "любовь"), ("Freund", "друг"), ("Schule", "школа"),
                ("Himmel", "небо"), ("Blume", "цветок"),
            ],
        },
    ]

    for deck_data in demo_decks:
        deck = Deck(
            name=deck_data["name"],
            description=deck_data["description"],
            color=deck_data["color"],
        )
        db.session.add(deck)
        db.session.flush()  # populate deck.id before creating cards

        for front, back in deck_data["cards"]:
            db.session.add(Card(deck_id=deck.id, front=front, back=back))

    db.session.commit()
    print("✅ Demo data seeded")


# ============================================================================
#  Entry Point
# ============================================================================

if __name__ == "__main__":
    with app.app_context():
        db.create_all()
        seed_demo_data()

    print("🚀 AnkiFlow running on http://localhost:8080")
    app.run(debug=True, port=8080)
