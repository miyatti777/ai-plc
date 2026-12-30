"""Private personal knowledge storage; no model API, watcher, or automatic dispatch.

The hosting AIPLC agent supplies a Policy from independently checked permission,
not from extracted conversation text. Caller/Policy are boundary assertions, not
identity authentication. The core validates schema/provenance and lifecycle;
semantic extraction remains the agent's responsibility. See personal-knowledge.md.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import fcntl
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata
import uuid

SCHEMA = 1
FILES = ("accepted.md", "candidates.md")
LOCK = ".personal-knowledge.lock"
JOURNAL = ".personal-knowledge.transaction.json"
BEGIN = "<!-- AI-PLC PERSONAL-KNOWLEDGE v1 BEGIN -->\n```json\n"
END = "\n```\n<!-- AI-PLC PERSONAL-KNOWLEDGE v1 END -->\n"
MAX_BYTES = 4 * 1024 * 1024
TOKEN = re.compile(r"^[a-zA-Z0-9_.:-]{1,160}$")
# ---- the word and shape check ----
# Defense in depth, not a PII classifier: a paraphrase, or a word or shape that is not listed, passes. The hosting agent
# still classifies what it hands over. A letter boundary is A-Z only: a Japanese character, a digit or _ beside an English
# word does not hide it.
_L, _R = r"(?<![A-Za-z])", r"(?![A-Za-z])"
_GAP = r"[\s_.-]*"
# A word that is ordinary by itself counts when something that looks like its value follows. The value is only looked at,
# not taken into the match (holds_secret_value reads on from there).
_IS = r"\W{0,3}(?:is|[はがハガ:=])\W{0,3}"
# A unit counts only right after the number: in "1234 本人" a space stands between, and a postal code can be followed by 名古屋.
_UNIT = r"(?:[千万億]?(?:円|ドル|ユーロ|人(?!事)|名|件|字|文字|語|個|枚|冊|本(?!人)|台|回|行|ページ|分|秒|時間|日|年|歩|度)|[万億¥$€£%])"
# An amount ends there, or goes on with a word that follows amounts. Anything else may be a place or a department, which can
# start with the same letter (名古屋, 本町, 日の出町, 人事部).
_AMOUNT_ENDS = (_UNIT + r"(?=\s*(?:$|[、。,.!?)」』】])|以上|以下|以内|未満|程度|前後|くらい|ぐらい|ほど|まで|から|の間|"
                r"[でをはにも]|が(?![丘原岡池谷崎浜峰峠沢野森台]))")
_DIGITS_NEXT = r"(?=(?:" + _IS + r"|\W{0,3})[0-9]{4,8}(?![0-9]|" + _UNIT + r"))"
_CODE_NEXT = r"(?=(?:" + _IS + r"|\W{0,3})(?=[A-Za-z-]*[0-9])[A-Za-z0-9-]{4,})"
_KATAKANA = {c: c + 0x60 for c in range(0x3041, 0x3097)}
_KANA = r"[ぁ-んァ-ヶー]"
# "OTP" is let through only when the word itself is what is talked about, up to the end of a short sentence. After the verb
# only its ending may follow (知った, 使いたくない, 教えてもらった): a free word there can be the value ("OTPという言葉を使ってひまわりにした").
_ENDING = (r"(?:[いえわらりびべしさきっん]{0,2}(?:[ただるうぶすくむ]|する|ない|なかった|た(?:い|くない|かった)|ます|ました|ません|にくい|やすい|"
           r"たことが(?:ある|ない)|[てで](?:いる|いた|いない|いなかった|います|みた|みる|みたい|おく|おいた|おきたい|ほしい|もらう|もらった|もらいたい|"
           r"くれた|しまった|きた|よかった)))?")
_LEARN = r"(?:知|覚え|学|教|調べ|説明|使|聞|習|理解|紹介)" + _ENDING
_UNCLEAR = r"が(?:ある|あった|あります|ありました|(?:分か|わか)" + _ENDING + r"|難し(?:い|かった)|出て(?:きた|くる|いた|いる))"
_TALK = (r"[」』\"')]?\s?(?:(?:という|っていう)(?:略語|略称|言葉|ことば|単語|用語|仕組み|しくみ)"
         r"(?:(?:を" + _LEARN + r"|について(?:" + _LEARN + r")?|の(?:話|意味|説明|由来|使い方)(?:を" + _LEARN + r"|" + _UNCLEAR + r")?|"
         + _UNCLEAR + r")?(?:です)?)?|とは(?:(?:何|なに)か?)?|って(?:何|なに)(?:か|ですか|の略か?)?)[。.!?]?$")
_TALK = "(?:" + _TALK + "|" + _TALK.translate(_KATAKANA) + ")"
# A value given before the word: digits (also one by one), kanji digits, digits read aloud in kana.
_READ_DIGIT = r"ぜろ|れい|いち|に|さん|よん|ご|ろく|なな|しち|はち|きゅう"
_VALUE_BEFORE_OTP = (r"(?:(?<![0-9])(?:[0-9]\s?){4,8}(?![0-9]|" + _UNIT + r")|(?:[〇零一二三四五六七八九][\s・-]?){4,8}|"
                     r"(?:(?:" + _READ_DIGIT + "|" + _READ_DIGIT.translate(_KATAKANA) + r")[\s・、]?){4,8})(?=[^0-9]{0,8}" + _L + r"otps?" + _R + r")")
# The same, one by one with a mark or a space between, or six and more in a row: the short readings (し, く, まる) count only here,
# because a few of them in a row are also ordinary words (しごくに, さんごくしに). Digits in groups joined by a hyphen count unless
# they read as a date or an amount. Looked for only in the forms that keep the marks (see _hits).
_READ_ANY = _READ_DIGIT + r"|し|く|まる|よ|ひと|ふた"
_ONE_READ = "(?:(?:" + _READ_ANY + "|" + _READ_ANY.translate(_KATAKANA) + r")|[〇零一二三四五六七八九]|(?<![0-9])[0-9](?![0-9]))"
_HYPHEN = "[-‐-―−ー]"
_DASH = r"\s?" + _HYPHEN + r"\s?"
_MONTH = r"(?:0?[1-9]|1[0-2])"
_DATED = (r"(?:(?:(?:19|20)?[0-9]{2}" + _HYPHEN + ")?" + _MONTH + _HYPHEN + r"(?:0?[1-9]|[12][0-9]|3[01])|"
          r"(?:19|20)[0-9]{2}" + _HYPHEN + _MONTH + r")(?![0-9]|" + _DASH + r"[0-9])")
_GROUPS_END = r"(?![0-9]|" + _DASH + r"[0-9]|[:/.,][0-9]|時|" + _UNIT + ")"
_SPLIT_BEFORE_OTP = re.compile(
    r"(?:(?:" + _ONE_READ + r"(?:ー?[\W_]{1,3}|ー)){3,11}" + _ONE_READ + r"|(?:" + _READ_ANY + r"){6,12}|(?:" + _READ_ANY.translate(_KATAKANA) + r"){6,12}|"
    r"(?<![0-9])(?<![0-9][-‐-―−ー:/.,])(?<![0-9][-‐-―−ー]\s)(?!" + _DATED + r")(?=[0-9]+" + _DASH + r")[0-9](?:(?:" + _DASH + r")?[0-9]){3,7}" + _GROUPS_END + r")"
    r"(?=[^0-9]{0,8}" + _L + r"otps?" + _R + r")", re.I)
# Words of secrets. Checked in every written form of a text.
SECRET_WORDS = (
    r"password|passwd|credentials?|クレデンシャル|" + _L + r"(?:pass" + _GAP + r"(?:word|code|phrase|key)s?|pwd|"
    r"(?:(?:api|app|client|consumer|shared)" + _GAP + r")?secrets?|(?:api|access|private|secret)" + _GAP + r"keys?|"
    r"otps?(?!" + _TALK + r")|one" + _GAP + r"time" + _GAP + r"(?:codes?|pins?|tokens?|pass)|"
    r"(?:api|access|auth|bearer|refresh)" + _GAP + r"tokens?|token(?!s)(?!" + _GAP + r"(?:counts?|limits?|usage|budgets?|costs?)" + _R + r")|"
    r"pin" + _GAP + r"(?:codes?|numbers?)|(?-i:PIN))" + _R + r"|"
    + _L + r"pin(?=" + _IS + r"[0-9])|" + _L + r"pin" + _DIGITS_NEXT + r"|" + _L + r"pin" + _GAP + r"(?:番号|コード)|"
    + _L + r"pw(?:(?=\W{0,3}(?:は|が|[:=]))|(?=\s(?:is\s)?(?=[!-~]*[0-9])[!-~]{4,}))|"
    r"(?<![ァ-ヶー])ピン(?:番号)?" + _DIGITS_NEXT + r"|確認番号" + _CODE_NEXT + r"|認証番号|"
    r"ワンタイム(?:コード|パス|キー|トークン|番号)|(?<!言い)合い?言葉|あいことば|"
    r"(?<!コン)パスワー*ド|パスコー*ド|パスフレー*ズ|(?<!ス)ピンコー*ド|シークレット|(?:認証|確認|セキュリティ|リカバリー|回復|復旧)コード|"
    r"(?:api|アクセス|秘密)" + _GAP + r"(?:キー|鍵)|秘密の質問|暗証|(?:あんしょう|アンショウ)(?:番号|ばんごう|バンゴウ)|"
    r"トークン(?!数|[のノ]?(?:数|量|上限|消費|使|節約|単価|料金))|(?:カード|口座)[のノ]?番号|"
    + _VALUE_BEFORE_OTP)
# The kana of an address (じゅうしょ) is let through only as the start of another word: 重症・重傷 (じゅうしょう) and 住職・重職
# (じゅうしょく), followed by the end, a mark, a kanji or a particle. Many places start with う or く and go on in kana (うえの, くまもと,
# くにたち), so a kana that does not read as a particle is refused, and so is anything with a house number or the letter of a
# place near it.
_NO_PLACE = r"(?!.{0,30}(?:[0-9]\s?-|丁目|番地|[0-9]\s?番|[県市区町村郡]))"
_ENDS = r"$|[、。,.!?」』)]"
_INJURY = (r"う" + _NO_PLACE + r"(?:" + _ENDS + r"|\s|(?!" + _KANA + r"|[0-9A-Za-z])\w|[をがはもにでやへ]|と(?!し(?!て))|の(?!ちょう|まち)|な(?!づき|ずき)|だ(?!し|ちょう)|"
           r"しゃ|か(?!わ|い)|ど|から|まで|より|らし[いくか]|みたい|じゃ|っぽ)")
_PRIEST = (r"く" + _NO_PLACE + r"(?:" + _ENDS + r"|を|の(?:はなし|こと)|さん|です|ではな|"
           r"(?:から|まで|には|では|とは|[のがはにともでへや])(?!" + _KANA + r"|[0-9]))")
_OTHER_WORD = "(?:" + _INJURY + "|" + _PRIEST + ")"
_OTHER_WORD_KATAKANA = ("(?:" + _OTHER_WORD.translate(_KATAKANA) + "|ウ" + _INJURY[1:] + "|ク" + _PRIEST[1:] + ")")
# Words of personal matters that are not the owner's low-risk statements.
PERSONAL_WORDS = (
    r"住所|じゅうしょ(?!" + _OTHER_WORD + r")|ジュウショ(?!" + _OTHER_WORD_KATAKANA + r")|メアド|メルアド|口座|家計|子ども|子供|こども|家族|健康|病歴|メールアドレス|マイナンバー|個人番号|"
    r"(?:電話|携帯|免許証|保険証|旅券|パスポート)の?番号|" + _L + r"(?:accounts?|address(?:es)?|child(?:ren)?|medical)" + _R)
SENSITIVE = re.compile(SECRET_WORDS + "|" + PERSONAL_WORDS, re.I)
_SECRET = re.compile(SECRET_WORDS, re.I)
_KEY_SHAPE = re.compile(
    r"(?<![A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{16,}|(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{8,}|gh[opsur]_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}|(?:AKIA|ASIA)[A-Z0-9]{16}|xox[a-z]-[A-Za-z0-9-]{10,}|"
    r"AIza[A-Za-z0-9_-]{30,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})|BEGIN [A-Z ]{0,20}PRIVATE KEY")
_EMAIL = re.compile(r"[\w.+-]\s?@\s?[\w-]+(?:\.[\w-]+)*\.[a-zA-Z]{2,}")
# A postal code: after its mark or name in any form, otherwise 123-4567 unless it is surely a range of amounts (a money sign
# right before it or a unit right after it, and neither number starts with 0).
_POSTAL = re.compile(
    r"(?:〒|郵便番号)\W{0,3}[はが]?\W{0,3}[0-9]{3}[\s-]?[0-9]{4}(?![0-9])|"
    r"(?<![0-9A-Za-z])(?![1-9][0-9]{2}-[1-9][0-9]{3}(?:(?<=[¥$€£]........)|" + _AMOUNT_ENDS + r"))[0-9]{3}-[0-9]{4}(?![0-9A-Za-z])")
_ABROAD = re.compile(r"\+\s?[1-9](?:[\s().-]{0,3}[0-9]){9,14}(?![0-9])")
# Not numbers of a person: a UUID, a long hash, a date with a time, the seconds since 1970 in ms or us.
_OPAQUE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|(?<![0-9a-z])(?=[0-9]*[a-f])[0-9a-f]{32,}(?![0-9a-z])", re.I)
_CLOCK = re.compile(r"(?:19|20)[0-9]{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01])(?:[01][0-9]|2[0-3])[0-5][0-9][0-9]*|1[6-9](?:[0-9]{11}|[0-9]{14})")
_YEAR = re.compile(r"(?:19|20)[0-9]{2}")
_RUN = re.compile(r"[0-9]+(?:[\s().・/_-]{1,3}[0-9]+)*")
_LISTED = re.compile(r"[0-9]+(?:[\s().,、・/_-]{1,3}[0-9]+)*")   # joined by a comma too
_AMOUNT = re.compile(r"(?<![0-9,])[1-9][0-9]{0,2}(?:,[0-9]{3})+(?![0-9])")   # 1,234,567
_CARD_GROUPS = ((4, 4, 4, 4), (4, 6, 5), (4, 6, 4))
# Four digits that read as a time of day, a year or a round amount: 1200-1300 1400-1500 is a timetable, not a card.
_HHMM = re.compile(r"(?:[01][0-9]|2[0-4])[0-5][0-9]")
_ROUND = re.compile(r"[1-9][0-9]{2}0")
_DASHES = re.compile("[\u2010-\u2015\u2212\u30fc](?=[0-9])")
_SPELLED = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9](?:[\s\W_]{1,3}[A-Za-z0-9]){2,}(?![A-Za-z0-9])")
_BETWEEN = re.compile(r"(?<![A-Za-z0-9])[\s・･·•_/|~.‐-―-]+|[\s・･·•_/|~.‐-―-]+(?![A-Za-z0-9])")
_PUNCTUATION = re.compile(r"[、。,:;'\"「」『』()\[\]【】<>*]")
_FILLERS = "\u3164\uffa0\u115f\u1160"
# Written by this program or checked as a time / the owner's own ID, so not a place where a sentence can be put.
_MADE_FIELDS = frozenset({"owner_id", "author_id", "event_sha256", "person_ref", "recorded_at", "valid_from", "valid_until",
                          "observed_at"})
# Reserved key namespaces. A stakeholder row is written only by the sheet-collect entry; its key carries
# the category, the Layer's scope_id (no dot, so a prefix of one scope never matches another), the row and the field.
STAKE_PREFIX = "stakeholder."
STAKE_KEY = re.compile(r"^stakeholder\.(work|private)\.([a-zA-Z0-9_:-]+)\.(S\d+)\.(relation|contact)$")
HEALTH_PREFIX = "owner.health."
HEALTH_KEY = re.compile(r"^owner\.health\.[a-z0-9_]{1,40}$")
# The owner's own health (personal-knowledge.md 22.3): the health words themselves are expected; any OTHER sensitive word (family,
# children, address, account, e-mail, ...) means the sentence is not only about the owner's own health.
HEALTH_WORDS = re.compile(r"健康|病歴|\bmedical\b", re.I)
HEALTH_TTL_DAYS = 30   # when the owner states no period
RESERVED_PREFIXES = (STAKE_PREFIX, HEALTH_PREFIX)
SHEET_TTL_DAYS = 90   # a sheet row is read for 90 days after it was last collected
CATEGORIES = ("work", "private", "plan")
CONSULT_CATEGORIES = CATEGORIES + ("undecided",)
ORIGINS = ("conversation", "sheet_collect")
ADOPTION_SCOPES = ("stakeholder_sheet", "health")


class KnowledgeError(ValueError):
    """A fixed, non-content error code safe to report in shared logs."""


def require(ok, code):
    if not ok:
        raise KnowledgeError(code)


def stamp(value):
    require(isinstance(value, str), "timestamp_required")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise KnowledgeError("invalid_timestamp") from None
    require(result.utcoffset() is not None, "timezone_required")
    return result


def digest(value):
    return hashlib.sha256(value).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def token(value):
    return isinstance(value, str) and bool(TOKEN.fullmatch(value))


def strip_marks(text):
    """NFKC, then every format / combining / control character removed (zero width, soft hyphen, selectors, fillers)."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text)
                   if unicodedata.category(ch) not in ("Cf", "Mn", "Me", "Cc", "Co", "Cn") and ch not in _FILLERS)


def _reads_as_a_list(groups):
    """Times, years or round amounts side by side. A number that passes the check digit of a card and starts as most
    cards do is still a card."""
    if not all(_YEAR.fullmatch(g) or _HHMM.fullmatch(g) or _ROUND.fullmatch(g) for g in groups):
        return False
    digits = [int(d) for d in "".join(groups)]
    check = sum(digits[-1::-2]) + sum(sum(divmod(2 * d, 10)) for d in digits[-2::-2])
    return not (digits[0] in (3, 4, 5, 6) and check % 10 == 0)


def _numbers(text):
    """Telephone and card numbers: a run of digits, or groups of digits with a mark or a space between them."""
    text = _OPAQUE.sub(" ", _DASHES.sub("-", text))
    for pattern in (_POSTAL, _ABROAD):
        yield from (m.group(0) for m in pattern.finditer(text))
    # What stands before a comma never excuses what follows it, so the runs without commas are looked at by themselves.
    listed = (run for run in _LISTED.finditer(_AMOUNT.sub("|", text)) if re.search("[,、]", run.group(0)))
    for run in (*_RUN.finditer(text), *listed):
        groups = re.findall("[0-9]+", run.group(0))
        for i, first in enumerate(groups):
            if 14 <= len(first) <= 16 and not _CLOCK.fullmatch(first):
                yield first
            for n in range(1, 6):
                part = groups[i:i + n]
                if len(part) < n:
                    break
                sizes = tuple(map(len, part))
                if sizes in _CARD_GROUPS and not _reads_as_a_list(part):
                    yield " ".join(part)
                # a telephone number at home starts with 0; "2026-01-03 1030-1130" does not hold one
                dated = len(first) == 2 and (first not in ("03", "04", "06") or any(_YEAR.fullmatch(g) for g in groups[max(0, i - 2):i]))
                # "0900-1000、150人" does not either: times, a comma and a count
                timed = run.re is _LISTED and sizes == (4, 4, 3) and all(_HHMM.fullmatch(g) for g in part[:2])
                if first[0] == "0" and sum(sizes) in (10, 11) and n <= 4 and sizes[-1] >= 3 and not dated and not timed:
                    yield " ".join(part)


@functools.lru_cache(maxsize=4096)
def _hits(text):
    """Every listed word or shape one string holds, looked for in the forms it can be written in: full width and
    zero-width characters settled, letters spelled one by one joined, spaces and marks taken out of a Japanese word."""
    base = " ".join(strip_marks(re.sub(r"\s+", " ", text)).split())
    spelled = _SPELLED.sub(lambda m: re.sub(r"[\s\W_]+", "", m.group(0)), base)
    tight = _BETWEEN.sub("", base)
    loose = _PUNCTUATION.sub("", tight)
    found = [m.group(0) for form in (base, spelled, tight) for m in SENSITIVE.finditer(form)]
    found += [m.group(0) for form in (loose, loose.translate(_KATAKANA)) for m in _SECRET.finditer(form)]
    found += [m.group(0) for form in (base, spelled) for m in _SPLIT_BEFORE_OTP.finditer(form)]
    found += [m.group(0) for pattern in (_KEY_SHAPE, _EMAIL) for m in pattern.finditer(base)]
    return tuple(found + [n for form in (base, spelled) for n in _numbers(form)])


def _strings(value, top=True):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for name, item in value.items():
            if name not in _MADE_FIELDS and not (top and name == "id"):   # a record's own id; source.id is looked at
                yield from _strings(item, False)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item, False)


def sensitive_content(value):
    # Every persisted string, not just the quoted original, one by one (JSON would turn a line break into a letter).
    # This is still a conservative pattern defense; the host supplies semantic risk.
    return any(_hits(text) for text in _strings(value))


def non_health_sensitive(value):
    """A sensitive word or shape other than the health words themselves, anywhere in what is persisted."""
    return any(not HEALTH_WORDS.fullmatch(hit) for text in _strings(value) for hit in _hits(text))


def holds_secret_value(text):
    """For words that may name a secret but must not carry one (an approval such as "do not keep passwords"): a key, a
    card number, or a secret word with something holding a digit right after it."""
    base = " ".join(strip_marks(re.sub(r"\s+", " ", text)).split())
    return bool(_KEY_SHAPE.search(base) or any(len(re.sub("[^0-9]", "", n)) >= 14 for n in _numbers(base)) or any(
        re.match(r"\s*(?:は|が|[:=]|is(?![A-Za-z]))?\W{0,3}(?=[!-~]*[0-9])[!-~]{4,}", base[m.end():]) for m in _SECRET.finditer(base)))


def outside_repository(root):
    """The store never lies in a git working tree: a commit there would publish the records."""
    root = Path(root)
    require(not any(os.path.lexists(p / ".git") for p in (root, *root.parents)), "store_inside_repository")
    return root


@dataclass(frozen=True)
class Policy:
    """Trusted host input; NEVER derive grants from a user's values or a payload.

    expires_at bounds permission; default_ttl_days is a separately chosen storage
    policy, not a statement about the person's past. None means unknown validity.
    Auxiliary lock/journal/temp files must be included in permission for this root.
    """
    root: str
    owner_id: str
    purpose: str
    valid_from: str
    expires_at: str
    authorization_ref: str
    actions: tuple[str, ...]
    processing_destination: str
    default_ttl_days: int | None = None
    permitted_sensitive_keys: tuple[str, ...] = ()
    # All four are built by the ordinary entry from the approved binding and the per-Layer grants, never
    # from an event. Defaults keep the behavior of a direct call unchanged.
    permitted_sensitive_prefixes: tuple[str, ...] = ()   # e.g. stakeholder.work.<scope_id>.
    writer_origin: str = "conversation"                  # conversation / sheet_collect
    adoption_scopes: tuple[str, ...] = ()                # exceptions that may be adopted: stakeholder_sheet / health
    unreadable_prefixes: tuple[str, ...] = ()            # a grant being revoked: still loadable, never selected


@dataclass(frozen=True)
class Caller:
    owner_id: str
    boundary: str  # owner_private / company / shared / unknown
    purpose: str
    processing_destination: str
    # work / private / plan / undecided, decided by the entry from the selected Layer. None: a direct call (unit tests),
    # which stores and reads records without readable_in exactly as before.
    consult_category: str | None = None


class Store:
    def __init__(self, policy: Policy, caller: Caller, *, clock=None):
        self.policy = policy
        self.caller = caller
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.root = Path(policy.root)

    def _authorize(self, action):
        p, c, now = self.policy, self.caller, self.clock()
        require(isinstance(now, datetime) and now.utcoffset() is not None, "clock_unknown")
        require(c.boundary == "owner_private", "private_caller_required")
        require(token(p.owner_id) and p.owner_id == c.owner_id, "owner_mismatch")
        require(token(p.purpose) and p.purpose == c.purpose, "purpose_mismatch")
        require(p.processing_destination and p.processing_destination == c.processing_destination,
                "processing_destination_mismatch")
        require(isinstance(p.authorization_ref, str) and bool(p.authorization_ref.strip()),
                "authorization_missing")
        require(stamp(p.valid_from) <= now < stamp(p.expires_at), "permission_expired_or_not_started")
        require(isinstance(p.actions, (tuple, list)) and all(isinstance(v, str) for v in p.actions),
                "invalid_action_policy")
        require(isinstance(p.permitted_sensitive_keys, (tuple, list)) and
                all(token(v) for v in p.permitted_sensitive_keys), "invalid_sensitive_policy")
        require(isinstance(p.permitted_sensitive_prefixes, (tuple, list)) and
                all(token(v) and v.endswith(".") for v in p.permitted_sensitive_prefixes) and
                isinstance(p.unreadable_prefixes, (tuple, list)) and
                all(token(v) and v.endswith(".") for v in p.unreadable_prefixes), "invalid_sensitive_policy")
        require(p.writer_origin in ORIGINS and isinstance(p.adoption_scopes, (tuple, list)) and
                set(p.adoption_scopes) <= set(ADOPTION_SCOPES), "invalid_origin_policy")
        require(c.consult_category is None or c.consult_category in CONSULT_CATEGORIES, "invalid_consult_category")
        require(action in p.actions, "action_not_permitted")
        require(p.default_ttl_days is None or
                (type(p.default_ttl_days) is int and 0 < p.default_ttl_days <= 3660), "invalid_storage_ttl")
        require(self.root.is_absolute() and ".." not in self.root.parts, "absolute_root_required")
        return now

    @contextlib.contextmanager
    def _directory(self):
        outside_repository(self.root)
        # Resolve every component through a dirfd without following any symlink.
        fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        try:
            try:
                for part in self.root.parts[1:]:
                    nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    os.close(fd)
                    fd = nxt
            except OSError:
                raise KnowledgeError("root_unavailable_or_link") from None
            st = os.fstat(fd)
            require(st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o700,
                    "root_owner_or_permissions")
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _file_meta(st):
        require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and
                stat.S_IMODE(st.st_mode) == 0o600 and st.st_nlink == 1,
                "file_owner_permissions_or_link")
        require(st.st_size <= MAX_BYTES, "file_too_large")

    def _read(self, fd, name, *, missing=False):
        try:
            f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            if missing:
                return None
            raise KnowledgeError("file_missing") from None
        except OSError:
            raise KnowledgeError("file_unavailable_or_link") from None
        try:
            self._file_meta(os.fstat(f))
            with os.fdopen(f, "rb", closefd=False) as stream:
                body = stream.read(MAX_BYTES + 1)
            require(len(body) <= MAX_BYTES, "file_too_large")
            return body
        finally:
            os.close(f)

    def _atomic(self, fd, name, body):
        require(isinstance(body, bytes) and len(body) <= MAX_BYTES, "invalid_write_size")
        # Existing destinations are inspected, never chmod'ed or followed.
        self._read(fd, name, missing=True)
        temp = ".personal-knowledge.tmp-" + uuid.uuid4().hex
        descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=fd)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
            os.fsync(fd)
        finally:
            try:
                os.unlink(temp, dir_fd=fd)
            except FileNotFoundError:
                pass

    @contextlib.contextmanager
    def _locked(self, action, *, create=False, exclusive=True):
        self._authorize(action)
        with self._directory() as fd:
            try:
                lock = os.open(LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except FileNotFoundError:
                require(create, "store_not_initialized")
                lock = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                               0o600, dir_fd=fd)
            except OSError:
                raise KnowledgeError("lock_unavailable_or_link") from None
            try:
                self._file_meta(os.fstat(lock))
                require(os.fstat(lock).st_size == 0, "invalid_lock")
                try:
                    fcntl.flock(lock, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise KnowledgeError("writer_busy") from None
                self._authorize(action)  # waiting/time change cannot extend permission
                yield fd
            finally:
                os.close(lock)

    @staticmethod
    def _json(body):
        try:
            return json.loads(body)
        except (ValueError, UnicodeError):
            raise KnowledgeError("invalid_store_json") from None

    def _decode(self, body, expected_state):
        try:
            text = body.decode("utf-8")
        except UnicodeError:
            raise KnowledgeError("invalid_store_encoding") from None
        require(text.count(BEGIN) == text.count(END) == 1 and text.endswith(END), "unsupported_legacy_format")
        prefix, contents = text.split(BEGIN)
        doc = self._json(contents.removesuffix(END))
        require(isinstance(doc, dict) and doc.get("schema_version") == SCHEMA and
                doc.get("owner_id") == self.policy.owner_id and token(doc.get("store_id")) and
                type(doc.get("revision")) is int and doc["revision"] >= 0 and
                isinstance(doc.get("records"), list) and isinstance(doc.get("blocked_keys"), list),
                "store_schema_mismatch")
        require(all(token(k) for k in doc["blocked_keys"]) and
                len(set(doc["blocked_keys"])) == len(doc["blocked_keys"]), "invalid_blocked_keys")
        people = doc.get("blocked_persons", [])
        require(isinstance(people, list) and all(token(k) for k in people) and
                len(set(people)) == len(people), "invalid_blocked_persons")
        gone = doc.get("blocked_sources", [])
        require(isinstance(gone, list) and all(token(k) for k in gone) and
                len(set(gone)) == len(gone), "invalid_blocked_sources")
        for record in doc["records"]:
            self._validate_record(record, expected_state)
        return prefix, doc

    def _permitted(self, key):
        return (key in self.policy.permitted_sensitive_keys or
                any(key.startswith(p) for p in self.policy.permitted_sensitive_prefixes))

    def _sheet_adoptable(self, record):
        """The one third-person exception (personal-knowledge.md 22.5): a row written by the sheet-collect entry under a
        Layer the owner granted. Checked when the record is made and every time the store is loaded."""
        source = record["source"]
        return (record.get("origin") == "sheet_collect" and "stakeholder_sheet" in self.policy.adoption_scopes and
                bool(STAKE_KEY.fullmatch(record["key"])) and self._permitted(record["key"]) and
                record["confirmation"] == "explicit" and record["risk"] == "third_party" and
                source["nature"] == "assertion" and source["subject"] == "other" and
                source.get("author_id") == self.policy.owner_id and record["value"] in source["original"])

    def _health_adoptable(self, record):
        """The second exception (personal-knowledge.md 22.3): the owner's own health, said plainly by the owner.
        Checked when the record is made and every time the store is loaded."""
        source = record["source"]
        return ("health" in self.policy.adoption_scopes and bool(HEALTH_KEY.fullmatch(record["key"])) and
                self._permitted(record["key"]) and record.get("origin") == "conversation" and
                record.get("readable_in") == ["private", "plan"] and
                record["confirmation"] == "explicit" and record["risk"] == "sensitive" and
                source["nature"] == "assertion" and source["subject"] == "owner" and
                source.get("author_id") == self.policy.owner_id and record["value"] in source["original"])

    def _withheld(self, record):
        """Whether the word check of this version finds something in a stored record. The lists grow from version to
        version, so a record an earlier version accepted can hold a word listed later. Such a record is not handed over
        (only its ID is told), and it stops neither the store nor the forget of that record. Never an error at loading:
        that would close the whole store, the way out included."""
        if record["key"].startswith(HEALTH_PREFIX):
            return non_health_sensitive(record)
        if record.get("origin") == "sheet_collect":   # what the sheet writer checks when it makes a row
            return sensitive_content([record["value"], record["source"]["original"]])
        return sensitive_content(record) and (record["status"] == "accepted" or not self._permitted(record["key"]))

    def _readable(self, record):
        """Whether the current consult may be handed this record (category and a grant being revoked). A record without
        readable_in is an earlier record: read in any consult. A direct call (no category) reads only those."""
        if any(record["key"].startswith(p) for p in self.policy.unreadable_prefixes):
            return False
        allowed = record.get("readable_in")
        if allowed is None:
            return True
        return self.caller.consult_category in allowed

    def _validate_record(self, record, expected_state):
        """The shape, the provenance and the permission of a record: made now or loaded. The word check is not part of
        this (_withheld for what is stored, _event_record for what is new)."""
        require(isinstance(record, dict) and token(record.get("id")) and token(record.get("key")) and
                type(record.get("version")) is int and record["version"] > 0 and
                record.get("owner_id") == self.policy.owner_id and
                record.get("status") in {"accepted", "candidate", "superseded", "withdrawn"},
                "record_schema_mismatch")
        require(record["status"] != "candidate" if expected_state == "accepted" else
                record["status"] in {"candidate", "withdrawn"}, "record_in_wrong_file")
        require(type(record.get("current")) is bool and
                isinstance(record.get("value"), str) and bool(record["value"]) and
                isinstance(record.get("interpretation"), str) and
                record.get("kind") in {"profile", "preference", "value", "situation"} and
                record.get("risk") in {"low", "sensitive", "third_party", "unknown"} and
                record.get("confirmation") in {"explicit", "candidate"} and
                record.get("period_origin") in {"statement", "policy", "unknown"} and
                isinstance(record.get("purposes"), list) and bool(record["purposes"]) and
                all(token(v) for v in record["purposes"]), "record_schema_mismatch")
        source = record.get("source")
        require(isinstance(source, dict) and set(source) == {"id", "author_id", "subject", "nature",
                "original", "location", "date_precision", "observed_at"}, "source_fields_mismatch")
        require(source.get("subject") in {"owner", "other", "unknown"} and
                source.get("author_id") == self.policy.owner_id, "source_schema_mismatch")
        require(isinstance(source, dict) and token(source.get("id")) and
                isinstance(source.get("location"), str) and bool(source["location"]) and
                isinstance(source.get("original"), str) and bool(source["original"]) and
                source.get("nature") in {"assertion", "inference", "uncertain", "repost", "quotation"} and
                source.get("date_precision") in {"exact", "day", "unknown"}, "source_schema_mismatch")
        require((source["date_precision"] == "unknown") == (source.get("observed_at") is None),
                "source_date_precision_mismatch")
        if source.get("observed_at") is not None:
            stamp(source["observed_at"])
        for k in ("valid_from", "valid_until", "recorded_at"):
            if record.get(k) is not None:
                stamp(record[k])
        if record.get("valid_from") and record.get("valid_until"):
            require(stamp(record["valid_from"]) < stamp(record["valid_until"]), "invalid_validity")
        sensitive = record["risk"] in {"sensitive", "third_party"} or source["subject"] == "other"
        require(not sensitive or self._permitted(record["key"]), "sensitive_content_not_permitted")
        allowed = record.get("readable_in")
        require(allowed is None or (isinstance(allowed, list) and bool(allowed) and
                len(set(allowed)) == len(allowed) and set(allowed) <= set(CATEGORIES)), "record_schema_mismatch")
        require(record.get("origin") in (None,) + ORIGINS and
                (record.get("person_ref") is None or token(record["person_ref"])), "record_schema_mismatch")
        if record.get("origin") == "sheet_collect":
            # A sheet row is adopted or absent: never a candidate, always with its category, period and person.
            m = STAKE_KEY.fullmatch(record["key"])
            require(bool(m) and allowed == [m.group(1), "plan"] and token(record.get("person_ref")) and
                    record["status"] in {"accepted", "superseded"} and
                    "stakeholder_sheet" in self.policy.adoption_scopes, "sheet_record_mismatch")
        else:
            require(record.get("person_ref") is None, "record_schema_mismatch")
        if record["key"].startswith(HEALTH_PREFIX):
            # The owner's health is adopted or absent (never a candidate), always readable in private and plan only,
            # and loadable only while the binding keeps the health scope on.
            require(record["status"] in {"accepted", "superseded", "withdrawn"} and
                    record.get("readable_in") == ["private", "plan"] and
                    "health" in self.policy.adoption_scopes, "health_record_mismatch")
            require(record["status"] != "accepted" or self._health_adoptable(record), "adopted_provenance_mismatch")
            return
        require(record["status"] != "accepted" or self._sheet_adoptable(record) or
                (record["confirmation"] == "explicit" and record["risk"] == "low" and
                 source["nature"] == "assertion" and source.get("subject") == "owner" and
                 source.get("author_id") == self.policy.owner_id and record["value"] in source["original"]),
                "adopted_provenance_mismatch")

    def _load(self, fd):
        require(self._read(fd, JOURNAL, missing=True) is None, "recovery_required")
        bodies = {name: self._read(fd, name) for name in FILES}
        decoded = [self._decode(bodies[name], state) for name, state in zip(FILES, ("accepted", "candidate"))]
        a, c = (d for _, d in decoded)
        require(all(a[k] == c[k] for k in ("store_id", "revision", "blocked_keys")), "split_store_revision")
        require(a.get("blocked_persons", []) == c.get("blocked_persons", []) and
                a.get("blocked_sources", []) == c.get("blocked_sources", []), "split_store_revision")
        records = a["records"] + c["records"]
        require(len({v["id"] for v in records}) == len(records), "duplicate_record_id")
        require(len({(v["key"], v["version"]) for v in records}) == len(records), "duplicate_record_version")
        current = [v["key"] for v in records if v["status"] == "accepted" and v["current"]]
        require(len(current) == len(set(current)), "multiple_current_versions")
        require(not set(current).intersection(a["blocked_keys"]), "blocked_record_current")
        return bodies, [p for p, _ in decoded], a, records

    def _commit(self, fd, before, after, action):
        self._authorize(action)
        require(all(self._read(fd, n, missing=True) == before[n] for n in FILES), "concurrent_change")
        tx = {"schema_version": SCHEMA, "owner_id": self.policy.owner_id,
              "before": {n: digest(v) if v is not None else None for n, v in before.items()},
              "after": {n: v.decode("utf-8") for n, v in after.items()}}
        # Journal contains only post-operation values. Forget never backs up its
        # deleted original. A crash commits forward, never restores forgotten data.
        self._atomic(fd, JOURNAL, encode(tx).encode())
        for n in FILES:
            self._authorize(action)
            require(self._read(fd, n, missing=True) == before[n], "concurrent_change")
            self._atomic(fd, n, after[n])
        self._authorize(action)
        os.unlink(JOURNAL, dir_fd=fd)
        os.fsync(fd)

    def _save(self, fd, bodies, prefixes, doc, records, action):
        newdoc = {k: copy.deepcopy(v) for k, v in doc.items() if k != "records"}
        newdoc["revision"] += 1
        after = {}
        for name, prefix in zip(FILES, prefixes):
            state = "candidate" if name == FILES[1] else "accepted"
            selected = [v for v in records if (v["status"] in {"candidate", "withdrawn"}
                        and v.get("file_origin") == "candidate") == (state == "candidate")]
            for v in selected:
                self._validate_record(v, state)
            after[name] = (prefix + BEGIN + encode({**newdoc, "records": selected}) + END).encode()
        self._commit(fd, bodies, after, action)
        return newdoc["revision"]

    def initialize(self):
        with self._locked("initialize", create=True) as fd:
            require(self._read(fd, JOURNAL, missing=True) is None, "recovery_required")
            before = {n: self._read(fd, n, missing=True) for n in FILES}
            require(all(v is None for v in before.values()), "unexpected_existing_files")
            doc = {"schema_version": SCHEMA, "owner_id": self.policy.owner_id,
                   "store_id": uuid.uuid4().hex, "revision": 0, "blocked_keys": [], "records": []}
            after = {n: ("# AI-PLC private " + n.removesuffix(".md") + "\n\n" +
                         BEGIN + encode(doc) + END).encode() for n in FILES}
            self._commit(fd, before, after, "initialize")
        return {"status": "initialized", "count": 0}

    def recover(self):
        with self._locked("recover") as fd:
            body = self._read(fd, JOURNAL, missing=True)
            if body is None:
                return {"status": "no_pending_transaction"}
            tx = self._json(body)
            require(isinstance(tx, dict) and tx.get("schema_version") == SCHEMA and
                    tx.get("owner_id") == self.policy.owner_id and
                    isinstance(tx.get("before"), dict) and isinstance(tx.get("after"), dict) and
                    set(tx["before"]) == set(tx["after"]) == set(FILES), "invalid_transaction")
            after = {}
            docs = []
            for n, state in zip(FILES, ("accepted", "candidate")):
                require(isinstance(tx["after"][n], str), "invalid_transaction")
                after[n] = tx["after"][n].encode()
                docs.append(self._decode(after[n], state)[1])
                old = self._read(fd, n, missing=True)
                require((digest(old) if old is not None else None) == tx["before"][n] or old == after[n],
                        "recovery_conflict")
            require(all(docs[0][k] == docs[1][k] for k in ("store_id", "revision", "blocked_keys")),
                    "invalid_transaction")
            for n in FILES:
                self._authorize("recover")
                if self._read(fd, n, missing=True) != after[n]:
                    self._atomic(fd, n, after[n])
            os.unlink(JOURNAL, dir_fd=fd)
            os.fsync(fd)
        return {"status": "recovered_forward"}

    def _event_record(self, event, now, person_ref=None):
        require(isinstance(event, dict) and token(event.get("key")), "invalid_event")
        sheet = self.policy.writer_origin == "sheet_collect"
        # stakeholder.* is written by the sheet-collect entry only, and that entry writes nothing else.
        require(sheet or not event["key"].startswith(STAKE_PREFIX), "reserved_key_namespace")
        require(not sheet or bool(STAKE_KEY.fullmatch(event["key"])), "sheet_key_required")
        require((person_ref is not None) == sheet, "person_ref_mismatch")
        source = event.get("source")
        require(isinstance(source, dict) and set(source) == {"id", "author_id", "subject", "nature",
                "original", "location", "date_precision", "observed_at"}, "source_fields_mismatch")
        require(isinstance(source, dict) and token(source.get("id")) and
                source.get("author_id") == self.policy.owner_id, "owner_source_required")
        require(source.get("subject") in {"owner", "other", "unknown"}, "subject_unknown")
        original = source.get("original")
        value = event.get("value")
        require(isinstance(original, str) and 0 < len(original) <= 2048 and
                isinstance(value, str) and 0 < len(value) <= 1024, "invalid_original_or_value")
        risk = event.get("risk")
        require(risk in {"low", "sensitive", "third_party", "unknown"}, "risk_required")
        health = event["key"].startswith(HEALTH_PREFIX)
        if health:
            # The owner's own health: adopted without a per-item question when every condition holds, otherwise not
            # stored at all (not even a candidate). The grant comes from the entry, never from the event.
            require(bool(HEALTH_KEY.fullmatch(event["key"])), "health_key_invalid")
            require("health" in self.policy.adoption_scopes and self._permitted(event["key"]), "health_scope_required")
            require(source["subject"] == "owner", "health_subject_not_owner")
            require(risk in {"low", "sensitive"} and source.get("nature") == "assertion" and
                    event.get("confirmation") == "explicit" and value in original and
                    not non_health_sensitive(event), "health_not_adoptable")
            risk = "sensitive"
        sensitive = risk in {"sensitive", "third_party"} or source["subject"] == "other" or sensitive_content(event)
        require(not sensitive or self._permitted(event["key"]), "sensitive_content_not_permitted")
        accepted = health or (risk == "low" and not sensitive and source["subject"] == "owner" and
                              source.get("nature") == "assertion" and event.get("confirmation") == "explicit" and
                              value in original)
        start = event.get("valid_from")
        end = event.get("valid_until")
        period_origin = "statement" if end is not None else "unknown"
        if health:
            # The period the owner stated, otherwise 30 days from now. Never open-ended; counted again at every save.
            start = now.isoformat() if start is None else start
            if end is None:
                end, period_origin = (now + timedelta(days=HEALTH_TTL_DAYS)).isoformat(), "policy"
        elif sheet:
            # The period of a sheet row is the storage rule (90 days from this collection), never a statement.
            require(start is None and end is None and token(person_ref), "sheet_row_not_adoptable")
            # Defense in depth: the entry already ran the wider word check on the sentence it built.
            require(not sensitive_content([value, original]), "sheet_row_not_adoptable")
            start, end = now.isoformat(), (now + timedelta(days=SHEET_TTL_DAYS)).isoformat()
            period_origin = "policy"
        elif end is None and self.policy.default_ttl_days is not None:
            start = now.isoformat() if start is None else start
            end = (now + timedelta(days=self.policy.default_ttl_days)).isoformat()
            period_origin = "policy"
        record = {"id": uuid.uuid4().hex, "key": event["key"], "version": 1,
                  "owner_id": self.policy.owner_id, "kind": event.get("kind"), "value": value,
                  "interpretation": event.get("interpretation", ""), "source": copy.deepcopy(source),
                  "confirmation": "explicit" if accepted else "candidate", "risk": risk,
                  "status": "accepted" if accepted else "candidate", "current": accepted,
                  "period_origin": period_origin, "valid_from": start, "valid_until": end,
                  "purposes": event.get("purposes"), "recorded_at": now.isoformat(),
                  "file_origin": "accepted" if accepted else "candidate",
                  "event_sha256": digest(encode(event).encode())}
        if sheet:
            record.update(origin="sheet_collect", person_ref=person_ref, confirmation=event.get("confirmation"),
                          readable_in=[STAKE_KEY.fullmatch(record["key"]).group(1), "plan"])
            # A row that does not meet every condition is not stored at all, not even as a candidate.
            require(event.get("confirmation") == "explicit" and self._sheet_adoptable(record),
                    "sheet_row_not_adoptable")
            record.update(status="accepted", current=True, file_origin="accepted")
        elif health:   # readable in private and plan consults only, whoever calls and whatever the consult
            record.update(origin="conversation", readable_in=["private", "plan"])
        elif self.caller.consult_category is not None:
            category = self.caller.consult_category
            record.update(origin="conversation",
                          readable_in=["work", "plan"] if category == "work" else ["private", "plan"])
        require(record["purposes"] == [self.policy.purpose], "event_purpose_mismatch")
        self._validate_record(record, record["file_origin"])
        require(not self._withheld(record), "sensitive_content_not_permitted")
        return record

    def apply(self, event, *, expected_revision=None, person_ref=None, guard=None):
        """guard: a check the entry runs after the lock is held and the store is loaded (a grant read again)."""
        action = event.get("action", "upsert") if isinstance(event, dict) else None
        require(action in {"upsert", "change", "correct", "withdraw", "forget", "refresh", "remove"}, "invalid_action")
        # A withheld record is known to the caller by its ID only, so a forget may name it by that.
        by_id = action == "forget" and "record_id" in event and "key" not in event
        allowed = ({"action", "record_id" if by_id else "key", "instruction_source_id"} if action in {"withdraw", "forget"} else
                   {"action", "key", "value"} if action == "refresh" else {"action", "key"} if action == "remove" else
                   {"action", "key", "value", "kind", "risk", "interpretation", "confirmation",
                    "purposes", "source", "valid_from", "valid_until", "replaces_version"})
        require(isinstance(event, dict) and set(event).issubset(allowed), "event_fields_mismatch")
        sheet = self.policy.writer_origin == "sheet_collect"
        # The sheet-collect writer has its own four operations; nobody else has refresh / remove.
        require(sheet == (action in {"refresh", "remove"}) or action in {"upsert", "change"}, "invalid_action")
        with self._locked(action) as fd:
            now = self._authorize(action)
            bodies, prefixes, doc, records = self._load(fd)
            if guard is not None:
                guard()
            if expected_revision is not None:
                require(type(expected_revision) is int and doc["revision"] == expected_revision, "revision_conflict")
            key = event.get("key")
            if by_id:
                # Named by an ID, only what is withheld goes. The key closes when nothing else of it is left.
                key = next((v["key"] for v in records if v["id"] == event["record_id"] and self._withheld(v)), None)
                require(key is not None, "target_not_found")
            require(token(key), "invalid_key")
            # stakeholder.* is the sheet writer's: a conversation cannot change, withdraw or forget it either.
            require(sheet or not key.startswith(STAKE_PREFIX), "reserved_key_namespace")
            related = [v for v in records if v["key"] == key]
            kept = [v for v in related if not self._withheld(v)] if by_id else []
            if action in {"refresh", "remove"}:
                require(bool(STAKE_KEY.fullmatch(key)), "sheet_key_required")
                require(bool(related), "target_not_found")
                if action == "remove":   # the body goes from both files; the key is not blocked (the sheet is the source)
                    records = [v for v in records if v["key"] != key]
                    rev = self._save(fd, bodies, prefixes, doc, records, action)
                    return {"status": "removed", "key": key, "affected_count": len(related), "revision": rev}
                current = next((v for v in related if v["status"] == "accepted" and v["current"]), None)
                require(current is not None and current.get("origin") == "sheet_collect", "target_not_found")
                require(event.get("value") == current["value"], "refresh_value_mismatch")
                current["valid_until"] = (now + timedelta(days=SHEET_TTL_DAYS)).isoformat()
                rev = self._save(fd, bodies, prefixes, doc, records, action)
                return {"status": "refreshed", "key": key, "version": current["version"], "id": current["id"],
                        "revision": rev}
            if action in {"forget", "withdraw"}:
                require(bool(related), "target_not_found")
                require(token(event.get("instruction_source_id")), "instruction_source_required")
                # The host must resolve ordinary-language scope before passing the
                # exact opaque key. An ambiguous phrase is never a wildcard.
                if key.startswith(HEALTH_PREFIX):
                    # The topic stays open (the owner may speak of it again); what was said is never brought back:
                    # the source IDs (no value) are kept and the same source is refused from now on.
                    gone = doc.setdefault("blocked_sources", [])
                    gone.extend(s for s in dict.fromkeys(v["source"]["id"] for v in related if v not in kept) if s not in gone)
                elif not kept and key not in doc["blocked_keys"]:
                    doc["blocked_keys"].append(key)
                if action == "forget":
                    records = [v for v in records if v["key"] != key or v in kept]
                else:
                    for v in related:
                        v["status"], v["current"] = "withdrawn", False
                rev = self._save(fd, bodies, prefixes, doc, records, action)
                return {"status": action, **({"id": event["record_id"], "kept_count": len(kept)} if by_id else {"key": key}),
                        "affected_count": len(related) - len(kept), "revision": rev}
            require(key not in doc["blocked_keys"], "withdrawn_key_requires_new_owner_decision")
            record = self._event_record(event, now, person_ref)
            require(not sheet or person_ref not in doc.get("blocked_persons", []), "person_forgotten")
            health = key.startswith(HEALTH_PREFIX)
            require(not health or record["source"]["id"] not in doc.get("blocked_sources", []), "source_forgotten")
            # Reusing one event ID with changed content is a conflict, not a new fact.
            for previous in related:
                if previous["source"]["id"] == record["source"]["id"]:
                    same = previous.get("event_sha256") == record["event_sha256"]
                    require(same, "source_event_conflict")
                    return {"status": "duplicate", "key": key, "revision": doc["revision"]}
            if action == "upsert" and record["status"] == "candidate" and any(
                    v["status"] == "candidate" and all(v[k] == record[k] for k in
                    ("value", "interpretation", "kind", "risk", "purposes")) for v in related):
                return {"status": "duplicate", "key": key, "revision": doc["revision"]}
            current = next((v for v in related if v["status"] == "accepted" and v["current"]), None)
            # The owner's health: every new source is a new version (same value or not) and its period starts again.
            if (current and current["value"] == record["value"] and record["status"] == "accepted"
                    and action == "upsert" and not health):
                return {"status": "duplicate", "key": key, "revision": doc["revision"]}
            if action in {"change", "correct"}:
                require(current is not None and record["status"] == "accepted", "confirmed_change_required")
                require(type(event.get("replaces_version")) is int and
                        event["replaces_version"] == current["version"], "version_conflict")
            elif current and record["status"] == "accepted" and not health:
                require(not sheet, "change_required")   # a changed sheet row names the version it replaces
                record.update(status="candidate", confirmation="candidate", current=False, file_origin="candidate")
            record["version"] = max((v["version"] for v in related), default=0) + 1
            if record["status"] == "accepted":
                for previous in related:
                    if previous["status"] == "accepted":
                        previous.update(status="superseded", current=False)
            records.append(record)
            rev = self._save(fd, bodies, prefixes, doc, records, action)
            return {"status": record["status"], "key": key, "version": record["version"],
                    "id": record["id"], "revision": rev}

    def select(self):
        """The records this consult may use. `withheld`: IDs of those that would be among them but hold a word or a shape
        the check finds today."""
        with self._locked("select", exclusive=False) as fd:
            now = self._authorize("select")
            _, _, doc, records = self._load(fd)
            selected = [copy.deepcopy(v) for v in records if
                        v["status"] == "accepted" and v["current"] and
                        v["key"] not in doc["blocked_keys"] and
                        self._readable(v) and
                        self.caller.purpose in v["purposes"] and
                        v.get("valid_from") is not None and v.get("valid_until") is not None and
                        stamp(v["valid_from"]) <= now < stamp(v["valid_until"])]
            return {"revision": doc["revision"], "records": [v for v in selected if not self._withheld(v)],
                    "withheld": [v["id"] for v in selected if self._withheld(v)]}

    def manage(self):
        """Candidates and old versions for the correction / withdrawal workflow: every record of this purpose the
        current consult may read. What it may not read is only counted (no key: a key can name a topic or a Layer), and
        what the word check finds something in is told by its ID (`withheld`)."""
        with self._locked("manage", exclusive=False) as fd:
            self._authorize("manage")
            _, _, doc, records = self._load(fd)
            mine = [v for v in records if self.caller.purpose in v["purposes"]]
            # A sheet row is corrected in its sheet, never here: its old versions and expired rows are only counted.
            readable = [copy.deepcopy(v) for v in mine if self._readable(v) and
                        not v["key"].startswith(STAKE_PREFIX)]
            return {"revision": doc["revision"], "records": [v for v in readable if not self._withheld(v)],
                    "withheld": [v["id"] for v in readable if self._withheld(v)], "unreadable_count": len(mine) - len(readable)}

    def list_keys(self):
        """For the sheet-collect entry: what the store holds under stakeholder.*, without any body."""
        with self._locked("list_keys", exclusive=False) as fd:
            self._authorize("list_keys")
            _, _, doc, records = self._load(fd)
            rows = [{"key": v["key"], "version": v["version"], "status": v["status"], "current": v["current"],
                     "value_sha256": digest(v["value"].encode("utf-8")), "valid_until": v.get("valid_until"),
                     "person_ref": v.get("person_ref"), "origin": v.get("origin")}
                    for v in records if v["key"].startswith(STAKE_PREFIX)]
            return {"revision": doc["revision"], "records": rows,
                    "blocked_persons": list(doc.get("blocked_persons", []))}

    def remove_prefixes(self, prefixes, *, guard=None):
        """Delete every record under the given reserved prefixes, bodies included; no key is blocked. Only from the
        entry's own operations (a grant revoked, a scope purged) — the prefixes never come from an event."""
        require(isinstance(prefixes, (tuple, list)) and bool(prefixes) and
                all(token(p) and p.endswith(".") and p.startswith(RESERVED_PREFIXES) for p in prefixes),
                "prefix_not_reserved")
        with self._locked("remove_prefix") as fd:
            self._authorize("remove_prefix")
            bodies, pre, doc, records = self._load(fd)
            if guard is not None:
                guard()
            keep = [v for v in records if not v["key"].startswith(tuple(prefixes))]
            gone = len(records) - len(keep)
            rev = self._save(fd, bodies, pre, doc, keep, "remove_prefix") if gone else doc["revision"]
            return {"status": "removed", "affected_count": gone, "revision": rev}

    def forget_person(self, person_ref, instruction_source_id):
        """The owner said to forget one person: every sheet row of that person goes, bodies included, and the person
        (the value made from the name, not the name) is blocked for every Layer and row from now on."""
        require(token(person_ref) and token(instruction_source_id), "instruction_source_required")
        with self._locked("forget_person") as fd:
            self._authorize("forget_person")
            bodies, pre, doc, records = self._load(fd)
            keep = [v for v in records if v.get("person_ref") != person_ref]
            gone = len(records) - len(keep)
            people = doc.setdefault("blocked_persons", [])
            if person_ref in people and not gone:
                return {"status": "forgotten", "affected_count": 0, "revision": doc["revision"]}
            if person_ref not in people:
                people.append(person_ref)
            rev = self._save(fd, bodies, pre, doc, keep, "forget_person")
            return {"status": "forgotten", "affected_count": gone, "revision": rev}


def main(argv=None):
    parser = argparse.ArgumentParser(description="The store itself; stdin JSON only. Ordinary use goes through personal_knowledge_entry.py.")
    parser.add_argument("--private-output", action="store_true",
                        help="Select records into this explicitly private caller's AI context; never redirect to Repo logs")
    args = parser.parse_args(argv)
    try:
        body = sys.stdin.buffer.read(MAX_BYTES + 1)
        require(len(body) <= MAX_BYTES, "request_too_large")
        request = Store._json(body)
        policy = Policy(**request["policy"])
        caller = Caller(**request["caller"])
        store = Store(policy, caller)
        action = request["action"]
        if action == "initialize":
            result = store.initialize()
        elif action == "recover":
            result = store.recover()
        elif action == "select":
            result = store.select()
            if not args.private_output:
                result = {"revision": result["revision"], "count": len(result["records"]), "withheld": result["withheld"],
                          "used": [{"id": v["id"], "version": v["version"]} for v in result["records"]]}
        else:
            event = request["event"]
            require(event.get("action", "upsert") == action, "request_action_mismatch")
            result = store.apply(event, expected_revision=request.get("expected_revision"))
        print(encode({"ok": True, **result}))
        return 0
    except KnowledgeError as exc:
        print(encode({"ok": False, "error": str(exc)}))
        return 2
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        # Do not print exception text, filesystem paths or input data.
        print(encode({"ok": False, "error": "operation_failed"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
