"""Small JSON-backed catalog for Telegram channel message codes."""
import json
import os
import re

from shared import DATA_DIR

CATALOG_FILE = os.path.join(DATA_DIR, "movies.json")


def _load_catalog() -> list[dict]:
    try:
        with open(CATALOG_FILE, "r", encoding="utf-8") as file:
            movies = json.load(file)
        if not isinstance(movies, list):
            return []
        return [
            item for item in movies
            if isinstance(item, dict)
            and isinstance(item.get("code"), int)
            and isinstance(item.get("title"), str)
            and isinstance(item.get("category"), str)
        ]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError) as exc:
        print(f"Kino katalogini yuklashda xatolik: {exc}")
        return []


MOVIES = _load_catalog()


def save_catalog() -> None:
    temp_file = CATALOG_FILE + ".tmp"
    try:
        with open(temp_file, "w", encoding="utf-8") as file:
            json.dump(MOVIES, file, ensure_ascii=False, indent=2)
        os.replace(temp_file, CATALOG_FILE)
    except OSError as exc:
        print(f"Kino katalogini saqlashda xatolik: {exc}")
        raise


def clean_category(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip())[:40]


_CATEGORY_ALIASES = {
    "multfilm": ("multfilm", "multfilmlar", "mультфильм", "animation", "cartoon", "bolalar uchun"),
    "Komediya": ("komediya", "komedi", "comedy", "kulgili"),
    "Drama": ("drama", "melodrama", "melodram", "oilaviy drama"),
    "Jangari": ("jangari", "boevik", "action", "jang", "urush filmi"),
    "Fantastik": ("fantastik", "fantastika", "fantasy", "sci-fi", "ilmiy fantastika"),
    "Sarguzasht": ("sarguzasht", "priklyucheniya", "adventure"),
    "Detektiv": ("detektiv", "detective", "kriminal", "crime", "tergov"),
    "Qo‘rqinchli": ("qo‘rqinchli", "ужас", "horror", "thriller", "triller"),
    "Tarixiy": ("tarixiy", "исторический", "historical", "tarix"),
    "Hujjatli": ("hujjatli", "documentary", "документальный", "documental"),
    "Serial": ("serial", "серия", "qism", "season", "fasl"),
}

_CATEGORY_HASHTAGS = {
    "multfilm": "Multfilm", "multfilmlar": "Multfilm", "cartoon": "Multfilm",
    "komediya": "Komediya", "comedy": "Komediya",
    "drama": "Drama", "melodrama": "Drama",
    "jangari": "Jangari", "action": "Jangari", "boevik": "Jangari",
    "fantastik": "Fantastik", "fantastika": "Fantastik", "fantasy": "Fantastik",
    "sarguzasht": "Sarguzasht", "adventure": "Sarguzasht",
    "detektiv": "Detektiv", "triller": "Qo‘rqinchli", "horror": "Qo‘rqinchli",
    "tarixiy": "Tarixiy", "hujjatli": "Hujjatli", "serial": "Serial",
}


def parse_movie_caption(caption: str, code: int) -> dict:
    """Extract best-effort title, category, and description from a channel caption."""
    text = (caption or "").replace("\r", "").strip()
    raw_lines = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n")]
    lines = [line for line in raw_lines if line]

    hashtag_category = None
    for hashtag in re.findall(r"#([\wʻ’'-]+)", text.lower()):
        tag = hashtag.replace("_", "")
        if tag in _CATEGORY_HASHTAGS:
            hashtag_category = _CATEGORY_HASHTAGS[tag]
            break

    category = hashtag_category
    if not category:
        lower_text = text.casefold()
        for candidate, aliases in _CATEGORY_ALIASES.items():
            if any(alias.casefold() in lower_text for alias in aliases):
                category = candidate
                break
    if not category:
        category = "Boshqa"

    title = ""
    title_pattern = re.compile(r"^(?:🎬\s*)?(?:kino\s*nomi|nomi|title|фильм|название)\s*[:：-]\s*(.+)$", re.I)
    for line in lines:
        match = title_pattern.match(line)
        if match:
            title = match.group(1).strip()
            break

    ignored_line = re.compile(
        r"^(?:#|🔞|✅|📥|🎬|📺|obuna|kanalga|tomosha|ko['‘’]?ring|"
        r"sifatli|yuklab|telegram|bot\b|reklama|barcha huquqlar|"
        r"подпис|смотрите|смотреть|трейлер|кино\s*код)",
        re.I,
    )
    if not title:
        for line in lines:
            candidate = re.sub(r"^[\W_]+", "", line).strip()
            candidate = re.sub(r"\s+#\w+.*$", "", candidate).strip()
            if not candidate or ignored_line.match(candidate):
                continue
            if len(candidate) < 3:
                continue
            title = candidate[:120]
            break
    if not title:
        title = f"Kino kodi {code}"

    description_lines = []
    for line in lines:
        if line == title or title in line:
            continue
        if line.startswith("#") or ignored_line.match(line):
            continue
        description_lines.append(line)
        if sum(map(len, description_lines)) > 600:
            break
    description = " ".join(description_lines)[:600]
    return {"code": code, "title": title, "category": category, "description": description}


def add_movie(code: int, title: str, category: str) -> bool:
    title = re.sub(r"\s+", " ", (title or "").strip())[:120]
    category = clean_category(category)
    if code <= 0 or not title or not category:
        raise ValueError("Kino kodi, nomi va kategoriyasi to‘ldirilishi shart.")
    if any(movie["code"] == code for movie in MOVIES):
        return False
    MOVIES.append({"code": code, "title": title, "category": category})
    save_catalog()
    return True


def upsert_movie(movie: dict) -> bool:
    """Add an automatically parsed movie or update its metadata by channel message ID."""
    code = int(movie["code"])
    title = re.sub(r"\s+", " ", str(movie.get("title", "")).strip())[:120]
    category = clean_category(str(movie.get("category", "Boshqa"))) or "Boshqa"
    description = re.sub(r"\s+", " ", str(movie.get("description", "")).strip())[:600]
    if code <= 0 or not title:
        return False
    normalized = {
        "code": code,
        "title": title,
        "category": category,
        "description": description,
    }
    for index, current in enumerate(MOVIES):
        if current["code"] == code:
            if current == normalized:
                return False
            MOVIES[index] = normalized
            save_catalog()
            return True
    MOVIES.append(normalized)
    save_catalog()
    return True


def add_movies(rows: list[dict]) -> tuple[int, int]:
    """Bulk-import catalog metadata; rows contain code/title/category."""
    existing_codes = {movie["code"] for movie in MOVIES}
    added = 0
    skipped = 0
    for row in rows:
        try:
            code = int(row["code"])
            title = re.sub(r"\s+", " ", str(row["title"]).strip())[:120]
            category = clean_category(str(row["category"]))
        except (KeyError, TypeError, ValueError):
            skipped += 1
            continue
        if code <= 0 or not title or not category or code in existing_codes:
            skipped += 1
            continue
        MOVIES.append({"code": code, "title": title, "category": category})
        existing_codes.add(code)
        added += 1
    if added:
        save_catalog()
    return added, skipped


def remove_movie(code: int) -> bool:
    for index, movie in enumerate(MOVIES):
        if movie["code"] == code:
            MOVIES.pop(index)
            save_catalog()
            return True
    return False


def categories() -> list[str]:
    return sorted({movie["category"] for movie in MOVIES}, key=str.casefold)


def list_movies(category: str | None = None) -> list[dict]:
    movies = MOVIES if category is None else [
        movie for movie in MOVIES if movie["category"].casefold() == category.casefold()
    ]
    return sorted(movies, key=lambda movie: movie["title"].casefold())


def get_movie(code: int):
    return next((movie for movie in MOVIES if movie["code"] == code), None)
