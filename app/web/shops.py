"""Readable names for what banks write in capitals with codes around it."""

import re

_PROCESSORS = re.compile(
    r"^(?:(?:SQ|SP|TM|PP|PAYPAL_?|SUMUP|ZETTLE_?|DOJO|DINES|DMN|NYX|LSP)\s*\*|TST-)\s*",
    re.IGNORECASE,
)
"""Companies that take the payment for the shop, which is named after them."""
_REFERENCE = re.compile(r"\*(?=\S*\d)[A-Z0-9]{6,}")
_COUNTRY = re.compile(r"\s+(?:GBR|LND|ENG)$")
_LEADING_NUMBER = re.compile(r"^\d{4,}\s+(?:-\s+)?(?=\S)")
_STORE_NUMBER = re.compile(r"(?<=[A-Za-z])\s*\b(?!(?:19|20)\d\d\b)\d{4,}\b.*$|(?<=[A-Za-z])\d{4,}$")
"""With what follows it, which is the branch."""
_PHONE = re.compile(r"\s[\d-]{8,}$")
_LONDON = re.compile(r"(?<!\bfor)(?<!\bof)(?<!\bin)(?<!\bto)(?<!\bat)\s+london$", re.IGNORECASE)
_WEBSITE = re.compile(
    r"^(?:www\.)?([\w-]+)\.(?:com|net|org|io|co(?:\.(?:uk?)?)?)(?:[\s/*].*)?$", re.IGNORECASE
)
"""With what follows it, which is a town or a reference. Banks may cut the address short."""
_KEEP = {"UK", "EU", "US", "USA", "ATM", "EE", "AI"}
_SHORT = {"LTD", "MR", "MRS", "DR", "ST"}


def shop_name(description: str) -> str:
    """Only for showing: rules and search still use the bank's own text."""
    name = " ".join(description.split())
    name = re.sub(r"^AMZN ?MKTPLACE.*", "Amazon Marketplace", name, flags=re.IGNORECASE)
    for pattern in (
        _COUNTRY,
        _PROCESSORS,
        _REFERENCE,
        _LEADING_NUMBER,
        _STORE_NUMBER,
        _PHONE,
        _LONDON,
    ):
        name = pattern.sub("", name).strip()
    if website := _WEBSITE.match(name):
        name = website[1][0].upper() + website[1][1:]
    words = name.replace("*", " ").strip(" ,-").split()
    words = words[:1] + [word for word in words[1:] if "/" not in word]
    words = [
        word
        for index, word in enumerate(words)
        if not index or word.lower() != words[index - 1].lower()
    ]
    is_capitals = " ".join(words).isupper()
    return " ".join(_word(word, is_capitals) for word in words) or description


def _word(word: str, is_capitals: bool) -> str:
    """Capitals become normal case, unless they look like an abbreviation."""
    if not word.isupper() or word in _KEEP or re.search(r"\d|^\w[.&]", word):
        return word
    if len(word) <= 3 and not is_capitals:
        return word
    is_word = word in _SHORT or re.search("[AEIOUY]", word)
    return word.capitalize() if is_word else word
