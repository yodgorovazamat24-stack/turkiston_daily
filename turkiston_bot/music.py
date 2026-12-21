"""
music.py - videodagi qo'shiqni aniqlash va SoundCloud natijalaridan asl nusxasini tanlash.

Bu fayl tarmoqsiz va aiogram'siz ishlaydi (faqat matn bilan), shuning uchun alohida sinash oson.
bot.py ichida:  import music
"""
import re

# Videoning o'z ovozi ("original sound - username" kabi) uchun nomlar: bunda ijrochi qo'shiq emas
_OWN_SOUND_PREFIXES = (
    "original sound", "original audio", "оригинальный звук", "оригинальное аудио",
    "original ses", "sonido original", "son original", "asl tovush", "orijinal ses",
)

# Asl nusxa o'rniga boshqa variant (remiks, qo'shiq ijrosi va h.k.) chiqib qolmasligi uchun
_BAD_WORDS = (
    "remix", "cover", "slowed", "nightcore", "karaoke", "instrumental", "reverb",
    "mashup", "lofi", "lo-fi", "edit", "sped up", "speed up", "8d", "bass boosted",
    "tiktok version", "live",
)


def _words(text: str) -> list:
    return re.findall(r"\w+", (text or "").lower())


def _has_word(text: str, word: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text) is not None


def music_from_info(info):
    """
    yt-dlp qaytargan video ma'lumotidan qo'shiq nomi va ijrochisini oladi.
    {"artist": ..., "track": ...} yoki None (qo'shiq aniqlanmasa / video egasining o'z ovozi bo'lsa).
    """
    if not isinstance(info, dict):
        return None

    track = str(info.get("track") or "").strip()
    artist = info.get("artist")
    if isinstance(artist, (list, tuple)):
        artist = ", ".join(str(a) for a in artist)
    artist = str(artist or "").strip()

    if not track:
        return None
    if any(track.lower().startswith(p) for p in _OWN_SOUND_PREFIXES):
        return None
    return {"artist": artist, "track": track}


def pick_best_match(entries, artist: str, track: str, min_duration: int = 60):
    """
    SoundCloud qidiruv natijalaridan (har biri: title, url yoki webpage_url, duration, uploader)
    eng mos asl nusxani tanlaydi. Ishonchli moslik topilmasa None qaytaradi.
    Noto'g'ri qo'shiq yuborgandan ko'ra, topilmadi deb aytgan yaxshi.
    """
    track_words = set(_words(track))
    if not track_words:
        return None
    artist_words = set(_words(artist))
    wanted = f"{track} {artist}".lower()
    allowed_bad = {b for b in _BAD_WORDS if _has_word(wanted, b)}

    best, best_score = None, 0.0
    for entry in entries or []:
        title = entry.get("title") or ""
        url = entry.get("webpage_url") or entry.get("url") or ""
        if not title or not url:
            continue

        duration = entry.get("duration")
        if isinstance(duration, (int, float)) and duration < min_duration:
            continue  # SoundCloud'dagi 30 soniyalik "preview" yoki qirqilgan variant

        title_low = title.lower()
        if any(_has_word(title_low, b) and b not in allowed_bad for b in _BAD_WORDS):
            continue  # remiks, cover va h.k. kerak emas

        haystack = set(_words(title)) | set(_words(entry.get("uploader") or ""))
        track_score = len(track_words & haystack) / len(track_words)
        if track_score < 0.75:
            continue

        artist_score = 0.0
        if artist_words:
            artist_score = len(artist_words & haystack) / len(artist_words)
            if artist_score < 0.5:
                continue  # nomi bir xil, lekin boshqa ijrochi bo'lishi mumkin

        score = track_score + 0.5 * artist_score
        if score > best_score + 1e-9:  # teng bo'lsa, qidiruvda yuqoriroq turgani qoladi
            best, best_score = {"title": title, "url": url}, score
    return best
