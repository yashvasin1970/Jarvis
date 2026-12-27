"""Splits a sentence into words and says what each word does in it, for Jarvis's voice (2026-12-25).

Kokoro's pronunciation library (misaki) asks spaCy for this, because some words sound different by role: "read the
record" / "I have read it" / "record this". spaCy is made of compiled files, and Windows' Smart App Control blocks
another one every few weeks; each time Jarvis lost his own voice. This is plain Python, so it can't be blocked. It knows
less grammar than spaCy, but only the words whose sound changes matter. kokoro_tts.py uses it when spaCy doesn't load.
"""
from __future__ import annotations

import re
from types import SimpleNamespace

DETS = set("the a an this these those my your his her its our their every each some any no another either neither whose "
           "which what both all few several many".split())
SUBJECTS = set("i you we they who".split())
THIRD = set("he she it".split())
OBJECTS = set("me him them us you it her".split())
BE = set("is are was were be been being am isn't aren't wasn't weren't i'm you're we're they're he's she's it's that's "
         "there's what's here's get gets got getting".split())
HAVE = set("have has had having haven't hasn't hadn't i've you've we've they've".split())
HELPERS = set("can could will would shall should may might must do does did can't cannot couldn't won't wouldn't shan't shouldn't "
              "mustn't don't doesn't didn't let's please i'll you'll we'll they'll he'll she'll it'll that'll i'd you'd we'd "
              "they'd he'd she'd".split())
PREPS = set("of in on at by for with from about into onto over after before between under through during without against "
            "within near per via like than as upon across behind beyond around off since until till toward towards inside "
            "outside among beside above below".split())
JOIN = set("and or but nor so yet because if when while although though unless whether where why how that".split())
ADVERBS = set("not never always often also just really very quite too then now still even only again already soon maybe perhaps "
              "usually sometimes rarely ever almost simply here there today tomorrow".split())
PAST = re.compile(r"\b(yesterday|ago|last (?:night|week|month|year|time|\w+day)|already|earlier|once|was|were|had|"
                  r"this morning)\b", re.I)
SHORT = re.compile(r"(?:(?:dr|mr|mrs|ms|prof|st|jr|sr|vs|etc|no|fig|approx|dept|inc|ltd|co|e\.g|i\.e|a\.m|p\.m)\.|"
                   r"(?:[a-z]\.){2,})$", re.I)
TOKEN = re.compile(r"\S+")
FRONT = "\"'“‘([{<$£€₹#*~`…—–-"
BACK = "\"'”’)]}>.,;:!?%*~`…—–-"
VOWEL_S = re.compile(r"(?:ss|us|is|ous)$")
# words that are mostly verbs after a noun ("students present their work"), and adjectives that usually stand before one
NOUNISH_END = re.compile(r"(?:tion|ment|ness|ity|ship|ism|ance|ence|er|or|ist|age|ure|s)$")


class Word:
    __slots__ = ("text", "tag_", "whitespace_")

    def __init__(self, text: str, space: str = "") -> None:
        self.text, self.whitespace_, self.tag_ = text, space, "NN"


def split(text: str) -> list[Word]:
    out: list[Word] = []
    pos = 0
    for m in TOKEN.finditer(text):
        if out and m.start() > pos:
            out[-1].whitespace_ = " "
        elif not out and m.start() > pos:
            pass
        piece, front, back = m.group(), [], []
        while len(piece) > 1 and piece[0] in FRONT and not re.match(r"[-–]\d|'\w{1,2}$|'(?:tis|twas|em|cause)\b", piece):
            front.append(piece[0])
            piece = piece[1:]
        while len(piece) > 1 and piece[-1] in BACK and not SHORT.search(piece):
            if piece.endswith("..."):
                back.append("...")
                piece = piece[:-3] or "."
                continue
            if piece[-1] == "'" and piece[-2:-1] in "sS" and "'" not in front:      # the students' work
                break
            back.append(piece[-1])
            piece = piece[:-1]
        middle = [p for p in re.split(r"(\.{3}|[—…]|–|(?<=[^\W\d_])[,;:!?/](?=[^\W\d_]))", piece) if p]
        out += [Word(p) for p in front + middle + back[::-1]]
        pos = m.end()
    return out


PUNCT = {".": ".", "!": ".", "?": ".", ",": ",", ";": ":", ":": ":", "-": ":", "–": ":", "—": ":", "…": ":", "...": ":",
         "(": "-LRB-", "[": "-LRB-", "{": "-LRB-", "<": "-LRB-", ")": "-RRB-", "]": "-RRB-", "}": "-RRB-", ">": "-RRB-",
         "“": "``", "‘": "``", "”": "''", "’": "''", "$": "$", "£": "$", "€": "$", "₹": "$", "#": "#", "%": "NN", "*": "NFP",
         "~": "NFP", "`": "NFP", "/": "SYM", "&": "CC", "+": "SYM", "=": "SYM", "@": "SYM"}


def _nounish(word: str, tag: str) -> bool:
    w = word.lower()
    return bool(word) and tag == "" and w[:1].isalpha() and w not in DETS | SUBJECTS | THIRD | OBJECTS | BE | HAVE | HELPERS \
        | PREPS | JOIN | ADVERBS and w != "to" and not w.endswith("ly")


def tag(words: list[Word]) -> list[Word]:
    n = len(words)
    fixed = [""] * n
    quote = False
    for i, w in enumerate(words):                                          # punctuation and numbers first
        t = w.text
        if t in ('"', "'"):
            fixed[i], quote = ("''" if quote else "``"), not quote
        elif t in PUNCT:
            fixed[i] = PUNCT[t]
        elif not any(c.isalnum() for c in t):
            fixed[i] = "NFP"
        elif re.fullmatch(r"[-+–]?\d[\d.,:/]*", t):
            fixed[i] = "CD"
    low = [w.text.lower().replace("’", "'") for w in words]
    ends = {".", ":", "-LRB-", "-RRB-", "``", "''", "NFP"}

    def start(i: int) -> bool:
        return i == 0 or fixed[i - 1] in ends or (fixed[i - 1] == "," and i >= 2 and low[i - 2] in ("please", "jarvis", "sir", "okay", "ok", "yes", "no"))

    def before(i: int) -> str:                                             # the last word that counts before i
        j = i - 1
        while j >= 0 and not fixed[j] and (low[j] in ADVERBS or (low[j].endswith("ly") and len(low[j]) > 4)):
            j -= 1
        return low[j] if j >= 0 and not (fixed[j] and fixed[j] != "CD") else ""

    sentence_from = 0
    for i, w in enumerate(words):
        if fixed[i]:
            w.tag_ = fixed[i]
            if fixed[i] == ".":
                sentence_from = i + 1
            continue
        t, x = w.text, low[i]
        nxt = low[i + 1] if i + 1 < n and not fixed[i + 1] else ""
        nxt_num = i + 1 < n and fixed[i + 1] in ("CD", "$")
        last = i + 1 >= n or fixed[i + 1] in ends | {","}
        prev = before(i)
        w.tag_ = _role(t, x, prev, nxt, nxt_num, last, start(i), low, i, sentence_from, fixed, words)
    return words


def _role(t, x, prev, nxt, nxt_num, last, start, low, i, begin, fixed, words) -> str:
    if x == "i":
        return "PRP" if t == "I" else "NN"
    if x == "a":
        return "NN" if (t == "A" and (last or not start)) else "DT"
    if len(t) > 1 and t.isupper() and t.isalpha() and not all(w.text.isupper() for w in words[max(0, i - 2):i + 3] if w.text.isalpha()):
        return "NNP"
    if x == "that":
        if start or last or prev in PREPS | BE | HELPERS | {"and", "all", "do", "did", "see", "at"}:
            return "DT"
        return "IN"
    if x in ("this", "these", "those", "the", "an", "every", "each", "some", "any", "no", "another"):
        return "DT"
    if x == "to":
        return "TO"
    if x == "used":
        return "VBN" if prev in BE | HAVE else "VBD"
    if x == "by":
        return "RB" if last else "IN"
    if x in PREPS and x not in ("like", "near", "inside", "outside", "over", "off"):
        return "IN"
    if x in SUBJECTS | THIRD | OBJECTS:
        return "PRP"
    if x in ("my", "your", "his", "her", "its", "our", "their"):
        return "PRP$"
    if x in ("and", "or", "but", "nor"):
        return "CC"
    if x in HELPERS and x not in ("do", "does", "did"):
        return "MD"
    if x in ("is", "are", "was", "were", "am", "has", "have", "had", "does", "do", "did"):
        return "VBZ" if x in ("is", "has", "does") else "VBD" if x in ("was", "were", "had", "did") else "VBP"
    if x in ADVERBS or (x.endswith("ly") and len(x) > 4):
        return "RB"
    follows_noun = bool(nxt) and _nounish(words[i + 1].text, "") or False
    object_next = nxt in DETS | OBJECTS | {"my", "that"} or nxt_num
    plural_verb = x.endswith("s") and not VOWEL_S.search(x)
    sentence = " ".join(low[begin:])

    if x in ("read", "reread"):
        if prev in HAVE | BE:
            return "VBN"
        if prev in THIRD:
            return "VBD"
        if prev in SUBJECTS or _nounish(prev, ""):
            return "VBD" if PAST.search(sentence) else "VB"               # (misaki says "red" for VBP)
        return "VB"
    if x in ("minute", "second", "evening", "morning"):
        return "NN"
    if x == "wound":
        return "VBD" if prev in SUBJECTS | THIRD | HAVE or nxt in ("up", "down") else "NN"
    if x.endswith("ing"):
        return "VBG"
    if x.endswith("ed") and len(x) > 4:
        return "VBN" if prev in BE | HAVE else ("JJ" if prev in DETS else "VBD")
    # verb places
    if prev == "to":
        return "VB"
    if prev in HELPERS:
        if prev in ("do", "does", "did") and x in ("not",):
            return "RB"
        return "VB"
    if prev in SUBJECTS:
        return "VBP"
    if prev in THIRD and plural_verb:
        return "VBZ"
    if prev in HAVE:
        return "VBN" if not object_next and not follows_noun and last else "NN"
    # places where a noun or an adjective stands
    if prev in DETS or prev in PREPS or prev in ("one", "two", "three", "more", "most", "new", "old", "other", "next", "last", "first", "good", "best") \
            or (i > 0 and fixed[i - 1] == "CD"):
        return "JJ" if follows_noun and not _verbish(nxt) else "NN"
    if prev in BE:
        return "JJ"
    if start or prev in ("and", "then", "or"):
        if object_next or nxt in ("me", "it", "up", "out", "down", "off"):
            return "VB"
        return "JJ" if follows_noun and x in ("live", "close", "separate", "present", "perfect") else "NN"
    if object_next and _nounish(prev, ""):
        return "VBZ" if plural_verb else "VBP"
    if x in ("live", "lives") and nxt in PREPS | {"here", "there"}:
        return "VBP"
    if follows_noun and x in ("live", "separate", "present", "perfect", "close", "moderate", "alternate", "appropriate"):
        return "JJ"
    return "NN"


def _verbish(word: str) -> bool:
    return word in BE | HAVE | HELPERS or word.endswith(("ed", "ing"))


class _Alignment:
    """Which of misaki's own words each of our words belongs to (only for texts with [word](/sounds/) marks)."""
    @staticmethod
    def from_strings(theirs: list[str], ours: list[str]):
        import numpy as np
        owner = [k for k, w in enumerate(theirs) for c in w if not c.isspace()]
        data, p = [], 0
        for w in ours:
            data.append(owner[p] if p < len(owner) else -1)
            p += sum(1 for c in w if not c.isspace())
        return SimpleNamespace(y2x=SimpleNamespace(data=np.array(data, dtype=int)))


def as_spacy() -> SimpleNamespace:
    """The three things misaki.en asks of spaCy."""
    return SimpleNamespace(
        __name__="word_roles",
        util=SimpleNamespace(is_package=lambda name: True),
        cli=SimpleNamespace(download=lambda name: None),
        load=lambda name, enable=None: (lambda text: tag(split(text))),
        training=SimpleNamespace(Alignment=_Alignment),
    )
