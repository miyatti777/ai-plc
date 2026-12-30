#!/usr/bin/env python3
"""AI-PLC の ID の形・番号・短い名前（tag）を扱う純粋な関数。

形:
    <prefix>-<MMDD>[-<N>][-<tag>][-SG<n>]...
    例: Q-0115（その日の 1 件目）／Q-0115-2（2 件目）／Q-0115-3-mokuj（3 件目。短い名前つき）
- N はその日の 2 件目から付ける（1 件目は付けない）。
- tag は英小文字で始まる英小文字・数字 2〜5 文字。付けなくてよい。
- 当てはまらない形（語を付けた独自の ID など）は解析せず、不透明な文字列のまま使う。

DB には触らない。番号を決めるロックと INSERT は quick_items.py が行う。
"""
import re

SCOPE_ID = re.compile(
    r"^(?P<prefix>[A-Z]{1,3})-(?P<mmdd>\d{4})"
    r"(?:-(?P<n>\d+))?"
    r"(?:-(?P<tag>[a-z][a-z0-9]{1,4}))?"
    r"(?P<sub>(?:-SG\d+)*)$")
TAG_RE = re.compile(r"[a-z][a-z0-9]{1,4}")
RESERVED = frozenset("tmp test todo wip null none new main head draft".split())
_RESERVED_SG = re.compile(r"sg\d")


class TagError(ValueError):
    code = "TAG_INVALID"


class TagExhausted(ValueError):
    code = "TAG_EXHAUSTED"


def parse(scope_id):
    """形に合えば {prefix, mmdd, n(int|None), tag(str|None), subs(tuple[int])}、合わなければ None"""
    m = SCOPE_ID.match(scope_id or "")
    if not m:
        return None
    subs = tuple(int(x) for x in re.findall(r"-SG(\d+)", m.group("sub")))
    return {"prefix": m.group("prefix"), "mmdd": m.group("mmdd"),
            "n": int(m.group("n")) if m.group("n") else None,
            "tag": m.group("tag"), "subs": subs}


def format_id(prefix, mmdd, n=None, tag=None, subs=()):
    """parse の逆。n が None か 1 なら番号を付けない"""
    parts = [prefix, mmdd]
    if n and n != 1:
        parts.append(str(n))
    if tag:
        parts.append(tag)
    parts.extend("SG%d" % s for s in subs)
    return "-".join(parts)


def sort_key(scope_id):
    """並べ替えの鍵。番号は数として比べる（10 件目を 2 件目の後に）。形に合わない ID は後ろに"""
    p = parse(scope_id)
    if p is None:
        return (1, scope_id or "", 0, "", ())
    return (0, p["prefix"] + "-" + p["mmdd"], p["n"] or 1, p["tag"] or "", p["subs"])


def used_numbers(scope_ids, prefix, mmdd):
    """その日（prefix-MMDD）に使われている N の集合。番号なし・tag 付き・独自の語が付いた形も数える"""
    base = "%s-%s" % (prefix, mmdd)
    used = set()
    for sid in scope_ids:
        if sid != base and not sid.startswith(base + "-"):
            continue
        p = parse(sid)
        if p is not None:
            used.add(p["n"] or 1)
            continue
        head = sid[len(base) + 1:].split("-", 1)[0]  # 次が数字ならその番号、違えば 1 件目
        used.add(int(head) if head.isdigit() else 1)
    return used


def used_tags(scope_ids, mmdd):
    """同じ MMDD の中で使われている tag（prefix は問わない）"""
    return {p["tag"] for p in map(parse, scope_ids) if p and p["mmdd"] == mmdd and p["tag"]}


def validate_tag(tag):
    """形と使えない語を確かめる。だめなら TagError"""
    if not isinstance(tag, str) or not TAG_RE.fullmatch(tag):
        raise TagError("tag %r は英小文字で始まる英小文字・数字 2〜5 文字にしてください" % (tag,))
    if tag in RESERVED or _RESERVED_SG.match(tag):
        raise TagError("tag %r は使えない語です（予約語・SG と紛れる語）" % tag)
    return tag


def dedupe_tag(tag, taken):
    """同じ日に同じ tag があれば、最後の 1 文字を 2〜9 に替えて空きを探す。無ければ TagExhausted"""
    if tag not in taken:
        return tag
    for digit in "23456789":
        cand = tag[:-1] + digit
        if cand in taken:
            continue
        try:
            return validate_tag(cand)
        except TagError:
            continue
    raise TagExhausted("tag %r は同じ日に %s まで使われています。--tag で別の語を渡してください"
                       % (tag, tag[:-1] + "9"))


def allocate(scope_ids, prefix, mmdd, tag=None):
    """今ある ID の一覧から次の (ID, n) を決める。空き番は埋めない（最大＋1）。tag は dedupe_tag を通したもの"""
    used = used_numbers(scope_ids, prefix, mmdd)
    n = max(used) + 1 if used else 1
    return format_id(prefix, mmdd, n, tag), n


def matches_short(scope_id, short):
    """ID そのもの・tag・MMDD-tag のどれかに当たるか（Sub は ID そのものでだけ当たる）"""
    if scope_id == short:
        return True
    p = parse(scope_id)
    if not p or not p["tag"] or p["subs"]:
        return False
    return short in (p["tag"], "%s-%s" % (p["mmdd"], p["tag"]))
