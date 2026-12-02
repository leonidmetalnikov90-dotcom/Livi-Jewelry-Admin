from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

VALID_CATEGORIES = (
    "Necklaces",
    "Earrings",
    "Sets",
    "Bracelets",
    "Lariats",
    "Chains",
    "Rings",
)

CATEGORY_LABELS_RU = {
    "Necklaces": "Колье",
    "Earrings": "Серьги",
    "Sets": "Комплекты",
    "Bracelets": "Браслеты",
    "Lariats": "Сотуары",
    "Chains": "Цепи",
    "Rings": "Кольца",
}

TRANSLIT_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "і": "i", "ң": "n", "ғ": "g", "ү": "u", "ұ": "u", "қ": "k", "ө": "o", "һ": "h",
}

_ITEM_WORDS = (
    "колье", "браслет", "серьг", "пусет", "кольц", "перстен",
    "булавк", "цепь", "сотуар", "чокер", "ожерель", "бусы", "кулон", "подвеск",
)

_PRICE_TOKEN_RE = re.compile(
    r"(?<!\d)(\d{1,3}(?:[\s.\u00a0]\d{3})+|\d{4,7})\s*(?:тг\.?|тенге|kzt|₸)?",
    flags=re.IGNORECASE,
)


def slugify(text: str) -> str:
    text = text.lower().strip()
    out: list[str] = []
    for ch in text:
        if ch in TRANSLIT_MAP:
            out.append(TRANSLIT_MAP[ch])
        elif ch.isascii() and ch.isalnum():
            out.append(ch)
        elif ch in (" ", "-", "_", "/"):
            out.append("-")
    slug = re.sub(r"-+", "-", "".join(out)).strip("-")
    return slug or "tovar"


def format_num(n: int) -> str:
    return f"{int(n):,}".replace(",", " ")


def normalize_title(title: str) -> str:
    return re.sub(r"[\s\W_]+", "", title.lower())


def detect_category(title: str) -> str:
    t_low = title.lower()
    if "браслет" in t_low:
        return "Bracelets"
    if "комплект" in t_low or "гарнитур" in t_low or re.search(r"\bсет\b", t_low):
        return "Sets"
    if "сотуар" in t_low or "украшение из" in t_low:
        return "Lariats"
    if "цепь" in t_low or "цепочк" in t_low:
        return "Chains"
    if "серьг" in t_low or "пусет" in t_low:
        return "Earrings"
    if "кольц" in t_low or "перстен" in t_low:
        return "Rings"
    return "Necklaces"


def detect_materials(title: str, description: str = "") -> list[str]:
    text = f"{title} {description}".lower()
    mats: list[str] = []
    if "жемчуг" in text:
        mats.append("Натуральный жемчуг")
    if "малахит" in text:
        mats.append("Натуральный малахит")
    if "агат" in text:
        mats.append("Натуральный агат")
    if "гранат" in text:
        mats.append("Натуральный гранат")
    if "аметист" in text:
        mats.append("Натуральный аметист")
    if "кварц" in text:
        mats.append("Розовый кварц")
    if "жадеит" in text:
        mats.append("Натуральный жадеит")
    if "тигров" in text:
        mats.append("Тигровый глаз")
    if "бирюз" in text:
        mats.append("Натуральная бирюза")
    if "коралл" in text:
        mats.append("Натуральный коралл")
    if "яшм" in text:
        mats.append("Яшма")
    if "флюорит" in text:
        mats.append("Натуральный флюорит")
    if "циркон" in text:
        mats.append("Цирконы")
    if "гематит" in text:
        mats.append("Гематит")
    if "авантюрин" in text:
        mats.append("Натуральный авантюрин")
    if "чешск" in text:
        mats.append("Чешское стекло")
    elif "стекл" in text:
        mats.append("Ювелирное стекло")
    if "хрустал" in text:
        mats.append("Горный хрусталь")
    if "амазонит" in text:
        mats.append("Амазонит")
    if "лунн" in text:
        mats.append("Лунный камень")
    if "лазурит" in text:
        mats.append("Лазурит")
    if "позолот" in text or "золот" in text:
        mats.append("Позолота")

    mats.append("Ювелирный сплав")
    return list(dict.fromkeys(mats))


@dataclass
class ParsedProductInput:
    title: str
    category: str
    price: int
    preorder: bool
    materials: list[str]
    elements: list[tuple[str, int]] = field(default_factory=list)
    description_hint: str = ""


def _parse_price_digits(raw_num: str) -> int:
    digits = re.sub(r"\D", "", raw_num)
    return int(digits) if digits else 0


def _clean_elem_name(name: str) -> str:
    n = re.sub(r"\s*(?:тг\.?|тенге|kzt|₸)\s*", " ", name, flags=re.IGNORECASE)
    n = re.sub(r"[\-–—]+", " ", n)
    n = re.sub(r"^(?:и|\+)\s+", "", n.strip(), flags=re.IGNORECASE)
    n = re.sub(r"\s+", " ", n).strip(" .:,;-")
    if n.lower().startswith("коле "):
        n = "Колье " + n[5:]
    if n:
        n = n[0].upper() + n[1:]
    return n


def parse_single_line(raw_input: str) -> ParsedProductInput:
    raw = (raw_input or "").strip()
    if not raw:
        raise ValueError("Введите название и цену товара, например: «Колье из агата 35.000 тг».")

    preorder = bool(re.search(r"под\s+заказ", raw, flags=re.IGNORECASE))
    note = " (под заказ)" if preorder else ""

    clean_raw = re.sub(r"\s*\(\s*под\s+заказ\s*\)\s*", " ", raw, flags=re.IGNORECASE)
    clean_raw = re.sub(r"\bпод\s+заказ\b", " ", clean_raw, flags=re.IGNORECASE)
    clean_raw = re.sub(r"\s+", " ", clean_raw).strip(" .,-")

    # Normalize period-separated clauses: "36000 тг. Серьги 12000 тг" -> "36000 тг, Серьги 12000 тг"
    normalized = re.sub(
        r"(\d[\d\s.\u00a0]*\d)\.\s*(тг|тенге|kzt|₸)",
        r"\1 \2",
        clean_raw,
        flags=re.IGNORECASE,
    )
    normalized = re.sub(
        r"(\d[\d\s.\u00a0]*\d\s*(?:тг|тенге|kzt|₸)?)\.\s+([А-ЯЁA-Z])",
        r"\1, \2",
        normalized,
    )

    chunks = [c.strip() for c in re.split(r"[,;\n]+", normalized) if c.strip()]

    elements: list[tuple[str, int]] = []
    for ch in chunks:
        matches = list(_PRICE_TOKEN_RE.finditer(ch))
        if not matches:
            continue
        m = matches[-1]
        price_val = _parse_price_digits(m.group(1))
        if price_val <= 0:
            continue
        raw_name = (ch[: m.start()] + " " + ch[m.end() :]).strip()
        name = _clean_elem_name(raw_name)
        if name:
            elements.append((name, price_val))

    if len(elements) == 1 and len(chunks) > 1:
        # e.g. "Колье из агата, ручная работа 35000 тг" — only one price for the whole line
        m_all = list(_PRICE_TOKEN_RE.finditer(clean_raw))
        if m_all:
            last_m = m_all[-1]
            price_val = _parse_price_digits(last_m.group(1))
            whole_name = _clean_elem_name(clean_raw[: last_m.start()] + " " + clean_raw[last_m.end() :])
            if whole_name and price_val > 0:
                elements = [(whole_name, price_val)]

    if not elements:
        matches = list(_PRICE_TOKEN_RE.finditer(clean_raw))
        if not matches:
            raise ValueError("Не удалось найти цену в строке. Укажите цену, например: «Колье из агата 35.000 тг».")
        last_m = matches[-1]
        price_val = _parse_price_digits(last_m.group(1))
        if price_val <= 0:
            raise ValueError("Цена должна быть больше нуля.")
        whole_name = _clean_elem_name(clean_raw[: last_m.start()] + " " + clean_raw[last_m.end() :])
        if not whole_name:
            raise ValueError("Не удалось распознать название украшения. Укажите название и цену.")
        elements = [(whole_name, price_val)]

    if len(elements) == 1:
        elem_name, elem_price = elements[0]
        title = f"{elem_name}{note}"
        category = detect_category(title)
        mats = detect_materials(title)
        return ParsedProductInput(
            title=title,
            category=category,
            price=elem_price,
            preorder=preorder,
            materials=mats,
            elements=[],
        )

    # Set with multiple elements and individual prices
    cleaned_elements: list[tuple[str, int]] = []
    for idx, (name, p) in enumerate(elements):
        n_clean = re.sub(
            r"^(?:комплект|сет|гарнитур)\s+из\s+(.*?)\s+(колье|браслет|серьги|кольцо|булавка|цепь|сотуар|чокер)",
            r"\2 из \1",
            name,
            flags=re.IGNORECASE,
        )
        n_clean = re.sub(r"^(?:комплект|сет|гарнитур)\s*:\s*", "", n_clean, flags=re.IGNORECASE)
        n_clean = re.sub(r"^(?:комплект|сет|гарнитур)\s+", "", n_clean, flags=re.IGNORECASE)
        n_clean = re.sub(r"\s+", " ", n_clean).strip(" .:,;-")
        if idx == 0 and n_clean and not any(w in n_clean.lower() for w in _ITEM_WORDS):
            if n_clean.lower().startswith("из "):
                n_clean = "Колье " + n_clean[0].lower() + n_clean[1:]
            else:
                n_clean = "Колье из " + n_clean[0].lower() + n_clean[1:]
        if n_clean:
            n_clean = n_clean[0].upper() + n_clean[1:]
        else:
            n_clean = name
        cleaned_elements.append((n_clean, p))

    total_price = sum(p for _, p in cleaned_elements)
    if len(cleaned_elements) == 2:
        first = cleaned_elements[0][0]
        second = cleaned_elements[1][0][0].lower() + cleaned_elements[1][0][1:]
        if " и " in first.lower():
            title = f"{first}, {second}{note}"
        else:
            title = f"{first} и {second}{note}"
    else:
        first = cleaned_elements[0][0]
        rest = [e[0][0].lower() + e[0][1:] for e in cleaned_elements[1:]]
        title = f"{first}, {', '.join(rest)}{note}"

    title = re.sub(r"^(?:комплект|сет|гарнитур)\s*:\s*", "", title, flags=re.IGNORECASE).strip()
    if title:
        title = title[0].upper() + title[1:]

    mats = detect_materials(title)
    return ParsedProductInput(
        title=title,
        category="Sets",
        price=total_price,
        preorder=preorder,
        materials=mats,
        elements=cleaned_elements,
    )
