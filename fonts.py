
"""
Font styles for KING selfbot (English/Latin letters + digits + Persian/Arabic).
"""
from typing import Dict, List, Tuple

# Each font: (key, display_name, sample)
# Mapping built from A-Z, a-z, 0-9

def _build_map(upper: str, lower: str, digits: str = "0123456789") -> Dict[str, str]:
    m = {}
    for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
        if i < len(upper):
            m[c] = upper[i]
    for i, c in enumerate("abcdefghijklmnopqrstuvwxyz"):
        if i < len(lower):
            m[c] = lower[i]
    for i, c in enumerate("0123456789"):
        if i < len(digits):
            m[c] = digits[i]
    return m

# Note: some unicode alphabets have holes (e.g. script H, fraktur C/H/I/R/Z).
# We fill holes with reasonable fallbacks.

_FONTS_RAW: List[Tuple[str, str, str, str, str]] = [
    # key, label, upper, lower, digits
    ("sans_bold", "Sans Bold", "𝗔𝗕𝗖𝗗𝗘𝗙𝗚𝗛𝗜𝗝𝗞𝗟𝗠𝗡𝗢𝗣𝗤𝗥𝗦𝗧𝗨𝗩𝗪𝗫𝗬𝗭", "𝗮𝗯𝗰𝗱𝗲𝗳𝗴𝗵𝗶𝗷𝗸𝗹𝗺𝗻𝗼𝗽𝗾𝗿𝘀𝘁𝘂𝘃𝘄𝘅𝘆𝘇", "𝟬𝟭𝟮𝟯𝟰𝟱𝟲𝟳𝟴𝟵"),
    ("sans_italic", "Sans Italic", "𝘈𝘉𝘊𝘋𝘌𝘍𝘎𝘏𝘐𝘑𝘒𝘓𝘔𝘕𝘖𝘗𝘘𝘙𝘚𝘛𝘜𝘝𝘞𝘟𝘠𝘡", "𝘢𝘣𝘤𝘥𝘦𝘧𝘨𝘩𝘪𝘫𝘬𝘭𝘮𝘯𝘰𝘱𝘲𝘳𝘴𝘵𝘶𝘷𝘸𝘹𝘺𝘻", "0123456789"),
    ("sans_bold_italic", "Sans Bold Italic", "𝘼𝘽𝘾𝘿𝙀𝙁𝙂𝙃𝙄𝙅𝙆𝙇𝙈𝙉𝙊𝙋𝙌𝙍𝙎𝙏𝙐𝙑𝙒𝙓𝙔𝙕", "𝙖𝙗𝙘𝙙𝙚𝙛𝙜𝙝𝙞𝙟𝙠𝙡𝙢𝙣𝙤𝙥𝙦𝙧𝙨𝙩𝙪𝙫𝙬𝙭𝙮𝙯", "0123456789"),
    ("mono", "Monospace", "𝙰𝙱𝙲𝙳𝙴𝙵𝙶𝙷𝙸𝙹𝙺𝙻𝙼𝙽𝙾𝙿𝚀𝚁𝚂𝚃𝚄𝚅𝚆𝚇𝚈𝚉", "𝚊𝚋𝚌𝚍𝚎𝚏𝚐𝚑𝚒𝚓𝚔𝚕𝚖𝚗𝚘𝚙𝚚𝚛𝚜𝚝𝚞𝚟𝚠𝚡𝚢𝚣", "𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿"),
    ("script", "Script", "𝒜ℬ𝒞𝒟ℰℱ𝒢ℋℐ𝒥𝒦ℒℳ𝒩𝒪𝒫𝒬ℛ𝒮𝒯𝒰𝒱𝒲𝒳𝒴𝒵", "𝒶𝒷𝒸𝒹ℯ𝒻ℊ𝒽𝒾𝒿𝓀𝓁𝓂𝓃ℴ𝓅𝓆𝓇𝓈𝓉𝓊𝓋𝓌𝓍𝓎𝓏", "0123456789"),
    ("bold_script", "Bold Script", "𝓐𝓑𝓒𝓓𝓔𝓕𝓖𝓗𝓘𝓙𝓚𝓛𝓜𝓝𝓞𝓟𝓠𝓡𝓢𝓣𝓤𝓥𝓦𝓧𝓨𝓩", "𝓪𝓫𝓬𝓭𝓮𝓯𝓰𝓱𝓲𝓳𝓴𝓵𝓶𝓷𝓸𝓹𝓺𝓻𝓼𝓽𝓾𝓿𝔀𝔁𝔂𝔃", "0123456789"),
    ("fraktur", "Fraktur", "𝔄𝔅ℭ𝔇𝔈𝔉𝔊ℌℑ𝔍𝔎𝔏𝔐𝔑𝔒𝔓𝔔ℜ𝔖𝔗𝔘𝔙𝔚𝔛𝔜ℨ", "𝔞𝔟𝔠𝔡𝔢𝔣𝔤𝔥𝔦𝔧𝔨𝔩𝔪𝔫𝔬𝔭𝔮𝔯𝔰𝔱𝔲𝔳𝔴𝔵𝔶𝔷", "0123456789"),
    ("bold_fraktur", "Bold Fraktur", "𝕬𝕭𝕮𝕯𝕰𝕱𝕲𝕳𝕴𝕵𝕶𝕷𝕸𝕹𝕺𝕻𝕼𝕽𝕾𝕿𝖀𝖁𝖂𝖃𝖄𝖅", "𝖆𝖇𝖈𝖉𝖊𝖋𝖌𝖍𝖎𝖏𝖐𝖑𝖒𝖓𝖔𝖕𝖖𝖗𝖘𝖙𝖚𝖛𝖜𝖝𝖞𝖟", "0123456789"),
    ("double", "Double Struck", "𝔸𝔹ℂ𝔻𝔼𝔽𝔾ℍ𝕀𝕁𝕂𝕃𝕄ℕ𝕆ℙℚℝ𝕊𝕋𝕌𝕍𝕎𝕏𝕐ℤ", "𝕒𝕓𝕔𝕕𝕖𝕗𝕘𝕙𝕚𝕛𝕜𝕝𝕞𝕟𝕠𝕡𝕢𝕣𝕤𝕥𝕦𝕧𝕨𝕩𝕪𝕫", "𝟘𝟙𝟚𝟛𝟜𝟝𝟞𝟟𝟠𝟡"),
    ("fullwidth", "Fullwidth", "ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ", "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ", "０１２３４５６７８９"),
]

FONT_MAPS: Dict[str, Dict[str, str]] = {}
FONT_LIST: List[Tuple[str, str]] = []  # (key, label)
for key, label, up, lo, di in _FONTS_RAW:
    FONT_MAPS[key] = _build_map(up, lo, di)
    FONT_LIST.append((key, label))

# Add Telegram Bold (works for Persian + English)
FONT_LIST.append(("tg_bold", "Bold (پررنگ)"))
FONT_LABELS: Dict[str, str] = {k: lbl for k, lbl in FONT_LIST}


# ---------------- Persian/Arabic styling ----------------
# Arabic/Persian letters that can connect to the next letter (right-joining / dual-joining)
_CONNECTABLE = set("بتثجچحخسشصضطظعغفقکگلمنهیئيپژگچه")
_ARABIC_RANGE = (
    ('\u0600', '\u06FF'),  # Arabic
    ('\u0750', '\u077F'),  # Arabic Supplement
    ('\u08A0', '\u08FF'),  # Arabic Extended-A
    ('\uFB50', '\uFDFF'),  # Arabic Presentation Forms-A
    ('\uFE70', '\uFEFF'),  # Arabic Presentation Forms-B
)

def _is_arabic(ch: str) -> bool:
    return any(a <= ch <= b for a, b in _ARABIC_RANGE)


def _kashida_style(text: str, count: int = 1) -> str:
    # Insert kashida (ـ) after connectable letters when followed by another Arabic letter
    if count <= 0:
        return text
    out = []
    chars = list(text)
    for i, ch in enumerate(chars):
        out.append(ch)
        if ch in _CONNECTABLE:
            # look ahead for next non-space Arabic letter
            j = i + 1
            while j < len(chars) and chars[j] == ' ':
                j += 1
            if j < len(chars) and _is_arabic(chars[j]):
                out.append('ـ' * count)
    return ''.join(out)


def _spaced_style(text: str, gap: str = ' ') -> str:
    # Add gap between Arabic/Persian letters (keeps words somewhat separated)
    out = []
    chars = list(text)
    for i, ch in enumerate(chars):
        out.append(ch)
        if _is_arabic(ch) and i + 1 < len(chars) and _is_arabic(chars[i + 1]):
            out.append(gap)
    return ''.join(out)


def _diacritic_style(text: str) -> str:
    # Add light decorative diacritics after Arabic letters (visual style, not meaningful)
    # Use a small cycle of marks that are common and not too intrusive.
    marks = ['\u064E', '\u0650', '\u064F', '\u0651', '\u064B']  # fatha, kasra, damma, shadda, fathatan
    out = []
    idx = 0
    for ch in text:
        out.append(ch)
        if _is_arabic(ch) and ch not in ('\u0640',) and not ('\u064B' <= ch <= '\u0652'):
            out.append(marks[idx % len(marks)])
            idx += 1
    return ''.join(out)


def _kashida_diacritic_style(text: str) -> str:
    # Mix kashida and light diacritics
    text = _kashida_style(text, 1)
    marks = ['\u064E', '\u0650', '\u064F']  # fatha, kasra, damma
    out = []
    idx = 0
    for ch in text:
        out.append(ch)
        if _is_arabic(ch) and ch != '\u0640' and not ('\u064B' <= ch <= '\u0652'):
            if idx % 2 == 0:
                out.append(marks[(idx // 2) % len(marks)])
            idx += 1
    return ''.join(out)


def _spaced_kashida_style(text: str) -> str:
    # space + kashida feel: insert thin space between letters
    out = []
    chars = list(text)
    for i, ch in enumerate(chars):
        out.append(ch)
        if _is_arabic(ch) and i + 1 < len(chars) and _is_arabic(chars[i + 1]):
            out.append('ـ')
            out.append(' ')
    return ''.join(out)


def _apply_persian_style(text: str, font_key: str) -> str:
    # Apply a Persian-friendly visual style depending on selected font.
    if font_key == "sans_bold":
        return _kashida_style(text, 1)
    if font_key == "sans_italic":
        return _diacritic_style(text)
    if font_key == "sans_bold_italic":
        return _kashida_style(text, 2)
    if font_key == "mono":
        return _spaced_style(text, ' ')
    if font_key == "script":
        return _kashida_diacritic_style(text)
    if font_key == "bold_script":
        return _kashida_style(text, 2)
    if font_key == "fraktur":
        return _spaced_kashida_style(text)
    if font_key == "bold_fraktur":
        return _kashida_style(text, 3)
    if font_key == "double":
        return _spaced_style(text, '  ')
    if font_key == "fullwidth":
        return _spaced_style(text, '‌')  # ZWNJ spacing
    return text


def apply_font(text: str, font_key: str) -> str:
    if not text or not font_key or font_key == "off":
        return text
    if font_key == "tg_bold":
        # Telegram markdown bold marker; actual rendering handled by caller for messages.
        # For name/bio (plain text fields) we fall back to sans_bold styling.
        m = FONT_MAPS.get("sans_bold", {})
        out = "".join(m.get(ch, ch) for ch in text)
        if any(_is_arabic(ch) for ch in text):
            out = _apply_persian_style(out, "sans_bold")
        return out
    m = FONT_MAPS.get(font_key)
    if not m:
        return text

    # 1) Map Latin letters/digits
    out = "".join(m.get(ch, ch) for ch in text)

    # 2) Apply Persian/Arabic styling if there is any Arabic script
    if any(_is_arabic(ch) for ch in text):
        out = _apply_persian_style(out, font_key)

    return out


def font_preview(font_key: str, sample: str = "King Self") -> str:
    return apply_font(sample, font_key)
