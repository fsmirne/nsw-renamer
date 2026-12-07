import re
import unicodedata

PREFIX_SEPARATOR = re.compile(r"^\s*(?:[:\-–—|]\s*)?")


SWITCH_2_EDITION_SUFFIX = re.compile(r"\s*[-–—:]?\s*Nintendo Switch 2 Edition\s*$", re.IGNORECASE)


def strip_switch_2_edition(name: str) -> str:
    """Updates adding Switch 2 support rename the game ('Game – Nintendo Switch 2 Edition'); drop that so updates match their base game."""
    return SWITCH_2_EDITION_SUFFIX.sub("", name)


def _strip_accents(text: str) -> str:
    """Fold accented Latin characters to plain ASCII base letters ('Pokémon' -> 'Pokemon') for Switch MTP/homebrew compatibility."""
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if not unicodedata.combining(ch))


def sanitize(name: str) -> str:
    """Make a title filename-safe and match the library style: 'Hero™: Tears' -> 'Hero Tears', 'MotoRace™23' -> 'MotoRace 23'."""
    name = re.sub(r"[‘’‛′]", "'", name)
    name = re.sub(r"[–—]", "-", name)
    name = re.sub(r"[™®©]", " ", name)
    name = _strip_accents(name)
    name = re.sub(r"\s*[:：]\s*", " ", name)
    name = re.sub(r"[\\/|]", "-", name)
    name = name.replace("[", "(").replace("]", ")")  # brackets are field delimiters in the filename format
    name = re.sub(r'[<>"?*\x00-\x1f]', "", name)
    return re.sub(r"\s+", " ", name).strip(" .")


WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
RENAMED_PATTERN = re.compile(r"^(?P<name>.+?) (?:\[(?P<dlc>[^\]]+)\])?\[(?P<id>[0-9A-Fa-f]{16})\]\[v\d+\](?:\[[A-Za-z]{2}\])?$")
BRACKETED = re.compile(r"\[[^\]]*\]")
GENERIC_DLC_TAGS = frozenset({"dlc"})
TRAILING_DLC_TAG = re.compile(r"^\s*DLC\s*$|\s+DLC\s*$", re.IGNORECASE)  # 'Explorer Kit DLC' -> 'Explorer Kit'; a bare 'DLC' is no name
ROMAN_NUMERAL = re.compile(r"^(?=[ivx]+$)x{0,3}(?:ix|iv|v?i{0,3})$")
SMALL_WORDS = frozenset({"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "vs"})


CJK = re.compile(r"[\u1100-\u11ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff66-\uff9f]")


def has_cjk(text: str) -> bool:
    """True if the text contains Japanese, Korean or Chinese characters."""
    return CJK.search(text) is not None


def _normalize_word(word: str) -> str:
    return _strip_accents(re.sub(r"['’]", "", word)).casefold()


def slug_words(text: str) -> list[str]:
    """'Grand Empire's Dominion® VII' -> ['grand', 'empires', 'dominion', 'vii']: case, apostrophes and punctuation are ignored."""
    return [_normalize_word(match.group()) for match in WORD.finditer(text)]


def dlc_name_without_game(dlc_name: str, *game_names: str) -> str:
    """titledb DLC names often repeat the game ('Game: Pack'); drop the longest given game name found at the start, compared word by word."""
    words = list(WORD.finditer(dlc_name))
    for game_words in sorted((slug_words(name) for name in game_names), key=len, reverse=True):
        if game_words and len(words) > len(game_words) and [_normalize_word(word.group()) for word in words[:len(game_words)]] == game_words:
            return PREFIX_SEPARATOR.sub("", dlc_name[words[len(game_words) - 1].end():], count=1).strip()
    return dlc_name


def parse_renamed(stem: str) -> tuple[str, str | None, int] | None:
    """(name, DLC name or None, title ID) for a filename already in this tool's format (country optional), else None."""
    match = RENAMED_PATTERN.match(stem)
    return (match.group("name"), match.group("dlc"), int(match.group("id"), 16)) if match else None


def title_case(words: list[str]) -> str:
    return " ".join(word.upper() if ROMAN_NUMERAL.match(word) else word if index > 0 and word in SMALL_WORDS else word.capitalize() for index, word in enumerate(words))


def dlc_name_from_filename(stem: str, game_name: str) -> str | None:
    """Recover a DLC name from a filename: our own format's DLC bracket minus a trailing 'DLC' (None if absent or just '[DLC]'), or the words after the game name in a scene-style name, ignoring [..] tags."""
    renamed = parse_renamed(stem)
    if renamed:
        dlc = TRAILING_DLC_TAG.sub("", renamed[1] or "")
        return dlc or None
    words, game_words = slug_words(BRACKETED.sub(" ", stem)), slug_words(game_name)
    for start in range(len(words) - len(game_words) + 1):
        if words[start:start + len(game_words)] == game_words:
            remainder = words[start + len(game_words):]
            while remainder and remainder[-1] in GENERIC_DLC_TAGS:
                remainder.pop()
            return title_case(remainder) if remainder else None
    return None


def build_filename(name: str, title_id: int, version: int, country: str, extension: str) -> str:
    return f"{sanitize(name)} [{title_id:016X}][v{version}][{country}]{extension}"


def build_dlc_filename(game_name: str, dlc_name: str, title_id: int, version: int, country: str, extension: str) -> str:
    return f"{sanitize(game_name)} [{sanitize(dlc_name)}][{title_id:016X}][v{version}][{country}]{extension}"
