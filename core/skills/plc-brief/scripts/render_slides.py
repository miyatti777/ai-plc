#!/usr/bin/env python3
"""Render a source-bound slide layout offline; create exactly one new HTML file.

The caller audits the meaning of every claim/status/relationship before saving.
IDs and exact quotes are structural evidence, never a semantic fact checker.
"""
import argparse
from bisect import bisect_left
from decimal import Decimal, InvalidOperation
import hashlib
import html
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

sys.dont_write_bytecode = True
from render_html import FormatError, markdown_body

MAX_SOURCE_BYTES = 1048576
MAX_LAYOUT_BYTES = 262144
MAX_HTML_BYTES = 8388608
MAX_BLOCKS = 1000
MAX_DEPTH = 16
ID = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,39}\Z')
SOURCE_ID = re.compile(r'P[0-9]{2,6}\Z')
BIDI = set('\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069')
RELATIONS = {'handoff': '受け渡し', 'sequence': '順序', 'association': '関連', 'condition': '条件付き分岐'}
TONES = ('neutral', 'info', 'success', 'pending')
FULLWIDTH = str.maketrans('０１２３４５６７８９．，＋－−', '0123456789.,+--')
# 桁区切り・小数・指数までを1つの数として読む。途中で切れる形（3,5・1.2.3）と、上付き・分数が続く数（10³・5½）は読まない
NUMBER = re.compile(r'(?<![0-9.])(?<![0-9],)[-+]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?'
                    r'(?![0-9]|[.,][0-9]|[eE][-+]?[0-9]|[\u00b2\u00b3\u00b9\u00bc-\u00be\u2070-\u209f\u2150-\u215f])')
CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def escape(value):
    # Literal CR is normalized by HTML parsers; an entity preserves textContent.
    return html.escape(value, quote=True).replace('\r', '&#13;')


def text(value, name, maximum, *, multiline=False, allow_empty=False):
    if not isinstance(value, str) or len(value) > maximum:
        raise FormatError(f'{name}: 文字列/上限{maximum}文字を確認してください')
    if not value.strip() and not (allow_empty and value == ''):
        raise FormatError(f'{name}: 空文字は使えません')
    allowed = '\t\n\r' if multiline else ''
    if any((ord(c) < 32 and c not in allowed) or ord(c) == 127 or c in BIDI for c in value):
        raise FormatError(f'{name}: 制御文字/表示方向制御は使えません')
    return value


def identifier(value, name):
    text(value, name, 40)
    if not ID.fullmatch(value):
        raise FormatError(f'{name}: ID形式が不正です')
    return value


def exact_keys(value, expected, name):
    if not isinstance(value, dict) or set(value) != set(expected):
        raise FormatError(f'{name}: 必須keyの欠落/未知keyがあります')


def array(value, name, minimum, maximum):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise FormatError(f'{name}: 配列は{minimum}〜{maximum}件です')
    return value


def nesting(value, depth=1):
    if not isinstance(value, (dict, list)):
        return
    if depth > MAX_DEPTH:
        raise FormatError('layoutの入れ子が深すぎます')
    children = value.values() if isinstance(value, dict) else value
    for child in children:
        nesting(child, depth + 1)


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise FormatError('重複JSON key: ' + key)
        result[key] = value
    return result


def reject_constant(value):
    raise FormatError('JSONの非有限値は使えません: ' + value)


def parse_layout(data):
    if len(data) > MAX_LAYOUT_BYTES:
        raise FormatError('layout bytes上限を超えています')
    value = json.loads(data.decode('utf-8'), object_pairs_hook=unique_pairs,
                       parse_constant=reject_constant)
    nesting(value)
    return value


def source_blocks(source):
    """Character offsets into the unchanged decoded source, including fences."""
    blocks = []
    start = None
    last_end = 0
    offset = 0
    fence = None
    for line in source.splitlines(keepends=True):
        content = line.rstrip('\r\n')
        marker = re.match(r'^(`{3,}|~{3,})', content)
        separator = not content.strip() and fence is None
        if separator:
            if start is not None:
                raw = source[start:last_end]
                blocks.append({'id': f'P{len(blocks)+1:02d}', 'start': start,
                               'end': last_end, 'text': raw,
                               'sha256': digest(raw.encode('utf-8'))})
                start = None
        else:
            if start is None:
                start = offset
            last_end = offset + len(content)
            if fence:
                if re.fullmatch(re.escape(fence[0]) + '{' + str(len(fence)) + ',}\\s*', content):
                    fence = None
            elif marker:
                fence = marker[1]
        offset += len(line)
    if start is not None:
        raw = source[start:last_end]
        blocks.append({'id': f'P{len(blocks)+1:02d}', 'start': start,
                       'end': last_end, 'text': raw,
                       'sha256': digest(raw.encode('utf-8'))})
    if not blocks or len(blocks) > MAX_BLOCKS:
        raise FormatError('元本文block数は1〜1000件です')
    return blocks


def references(value, name, blocks):
    array(value, name, 1, 20)
    seen = set()
    for ref in value:
        if not isinstance(ref, str) or not SOURCE_ID.fullmatch(ref) or ref not in blocks:
            raise FormatError(f'{name}: 元本文に存在しないIDです')
        if ref in seen:
            raise FormatError(f'{name}: 重複IDです')
        seen.add(ref)


def refs_html(refs):
    return '<div class="refs">' + ''.join(
        f'<a href="#source-{ref}">出典 {ref}</a>' for ref in refs) + '</div>'


def keys(value, required, name, optional=()):
    if not isinstance(value, dict) or not set(required) <= set(value) or set(value) - set(required) - set(optional):
        raise FormatError(f'{name}: 必須keyの欠落/未知keyがあります')


def claim(value, name, blocks, maximum=240, *, lines=8):
    keys(value, ['text', 'source_block_ids'], name, ['strong_phrases'])
    raw = value['text']
    text(raw, name + '.text', maximum, multiline=True)
    parts = raw.split('\n')
    if len(parts) > lines or any(not p.strip() for p in parts) or '\t' in raw or '\r' in raw:
        raise FormatError(f'{name}: LFだけ使用可、空行なし、上限{lines}行です')
    references(value['source_block_ids'], name + '.source_block_ids', blocks)
    matches = []
    phrases = array(value.get('strong_phrases', []), name + '.strong_phrases', 0, 4)
    for phrase in phrases:
        text(phrase, name + '.strong_phrase', 120)
        start = raw.find(phrase)
        if start < 0 or raw.find(phrase, start + 1) >= 0:
            raise FormatError(f'{name}: 強調語は本文に一度だけ存在する必要があります')
        end = start + len(phrase)
        if any(start < b and a < end for a, b in matches):
            raise FormatError(f'{name}: 強調範囲の重複は使えません')
        matches.append((start, end))


def claim_html(value):
    raw = value['text']
    spans = sorted((raw.index(phrase), raw.index(phrase) + len(phrase))
                   for phrase in value.get('strong_phrases', []))
    out = []; start = 0
    for a, b in spans:
        out.extend([escape(raw[start:a]), '<strong>', escape(raw[a:b]), '</strong>']); start = b
    out.append(escape(raw[start:]))
    return ''.join(out).replace('\n', '<br>')


ROLE_ARROW = '<svg viewBox="0 0 70 18" aria-hidden="true" focusable="false"><path d="M2 9h60m-6-5 6 5-6 5" fill="none" stroke="currentColor" stroke-width="2"/></svg>'


def correspondence_html(value, path='layout'):
    """Every claim, connector and value gets its own citations in the appendix."""
    out = []
    if isinstance(value, dict):
        if 'text' in value and 'source_block_ids' in value:
            out.append(f'<li><code>{escape(path)}</code>：{claim_html(value)}{refs_html(value["source_block_ids"])}</li>')
            return ''.join(out)
        if 'relation_kind' in value:
            relation = RELATIONS[value['relation_kind']]
            out.append(f'<li><code>{escape(path)}</code>：{escape(value["from"])} → {escape(value["to"])}、{relation}：{escape(value["label"])}{refs_html(value["relation_source_block_ids"])}<div class="source-text">根拠の引用：{escape(value["evidence_quote"])}</div></li>')
        if 'value_source_block_ids' in value:
            out.append(f'<li><code>{escape(path)}</code>：値 {value["value"]}{refs_html(value["value_source_block_ids"])}<div class="source-text">根拠の引用：{escape(value["evidence_quote"])}</div></li>')
        for k, v in value.items():
            out.append(correspondence_html(v, path + '.' + k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            out.append(correspondence_html(v, path + f'[{i}]'))
    return ''.join(out)


def render(source_bytes, layout, title, scope='', checked_at='', base_dir=None,
           source_kind='saved_brief'):
    if not isinstance(source_bytes, bytes) or len(source_bytes) > MAX_SOURCE_BYTES:
        raise FormatError('元本文は1MiB以下のUTF-8 bytesです')
    source = source_bytes.decode('utf-8')
    if any((ord(c) < 32 and c not in '\t\n\r') or ord(c) == 127 for c in source):
        raise FormatError('元本文にNUL/C0/DEL制御文字があります')
    text(title, 'title', 80)
    text(scope, 'scope', 80, allow_empty=True)
    text(checked_at, 'checked-at', 160, allow_empty=True)
    if source_kind not in ('saved_brief', 'current_brief'):
        raise FormatError('source-kindが不正です')
    base = Path(base_dir or Path.cwd()).resolve()
    if not base.is_dir():
        raise FormatError('base-dirが存在しません')
    blocks = source_blocks(source)
    source_hash = digest(source_bytes)
    validate_layout(layout, source_hash, {b['id']: b for b in blocks})
    body = markdown_body(source, base)
    return render_page(source, source_hash, blocks, body, layout, title, scope, checked_at, source_kind)


def choice(value, allowed, name):
    if not isinstance(value, str) or value not in allowed:
        raise FormatError(f'{name}: 未対応の選択値です')


def quote_refs(value, refs_key, name, blocks):
    references(value[refs_key], name + '.' + refs_key, blocks)
    quote = text(value['evidence_quote'], name + '.evidence_quote', 1000, multiline=True)
    if not any(quote in blocks[r]['text'] for r in value[refs_key]):
        raise FormatError(name + ': 引用が指定出典に存在しません')


def quoted_numbers(quote, refs, blocks):
    """引用の範囲に丸ごと入る数。引用が数の途中で切れていても、元本文での前後で判定する。"""
    result = []
    for r in refs:
        whole = blocks[r]['text']
        numbers = [(m.start(), m.end(), m[0].replace(',', '')) for m in NUMBER.finditer(whole.translate(FULLWIDTH))]
        starts = [n[0] for n in numbers]
        start = whole.find(quote)
        while start >= 0:
            i = bisect_left(starts, start)
            while i < len(numbers) and numbers[i][1] <= start + len(quote):
                result.append(numbers[i][2])
                i += 1
            start = whole.find(quote, start + 1)
    return result


def validate_layout(layout, source_hash, blocks):
    """Bounded visual primitives, with no required semantic slide slots."""
    nesting(layout)
    exact_keys(layout, ['schema_version', 'source_sha256', 'deck_title', 'slides'], 'layout')
    if layout['schema_version'] != '3.0':
        raise FormatError('schema_versionは文字列3.0です')
    if layout['source_sha256'] != source_hash:
        raise FormatError('source_sha256が元bytesと一致しません')
    claim(layout['deck_title'], 'deck_title', blocks, 80, lines=3)
    slide_ids = set()
    deck_count = 0
    for s in array(layout['slides'], 'slides', 1, 8):
        exact_keys(s, ['id', 'main_message', 'rationale', 'components'], 'slide')
        sid = identifier(s['id'], 'slide.id')
        if sid in slide_ids:
            raise FormatError('slide.idが重複しています')
        slide_ids.add(sid)
        claim(s['main_message'], 'main_message', blocks, 80, lines=3)
        text(s['rationale'], 'rationale', 600)
        nodes = {}; connectors = []

        def component(v, depth=1):
            nonlocal deck_count
            if depth > 4 or not isinstance(v, dict):
                raise FormatError('component深度は4以下、objectが必要です')
            deck_count += 1
            if deck_count > 200 or len(nodes) >= 60:
                raise FormatError('component数は各slide60以下/deck200以下です')
            cid = identifier(v.get('id'), 'component.id')
            if cid in nodes:
                raise FormatError('component.idがslide内で重複しています')
            nodes[cid] = v
            k = v.get('kind')
            choice(k, ('group', 'text', 'shape', 'connector', 'bars'), 'component.kind')
            if k == 'group':
                exact_keys(v, ['id', 'kind', 'arrangement', 'columns', 'ratio', 'gap', 'surface', 'children'], 'group')
                choice(v['arrangement'], ('stack', 'grid'), 'arrangement')
                if type(v['columns']) is not int or not 1 <= v['columns'] <= 4:
                    raise FormatError('columnsは整数1〜4です')
                choice(v['ratio'], ('equal', 'wide-left', 'wide-right'), 'ratio')
                if (v['arrangement'] == 'stack' and (v['columns'] != 1 or v['ratio'] != 'equal')) or (v['ratio'] != 'equal' and v['columns'] != 2):
                    raise FormatError('stackは1列equal、非equal比率はgrid2列です')
                choice(v['gap'], ('compact', 'normal', 'wide'), 'gap')
                choice(v['surface'], ('none', 'panel', 'dark', 'tinted'), 'surface')
                for child in array(v['children'], 'children', 1, 20):
                    component(child, depth + 1)
            elif k in ('text', 'shape'):
                field = 'role' if k == 'text' else 'form'
                exact_keys(v, ['id', 'kind', field, 'claim', 'tone'], k)
                choice(v[field], ('title', 'heading', 'body', 'caption', 'metric') if k == 'text' else ('box', 'circle', 'diamond', 'rule'), field)
                choice(v['tone'], TONES, 'tone')
                claim(v['claim'], k + '.claim', blocks)
            elif k == 'connector':
                exact_keys(v, ['id', 'kind', 'from', 'to', 'label', 'relation_kind', 'relation_source_block_ids', 'evidence_quote'], k)
                identifier(v['from'], 'from'); identifier(v['to'], 'to')
                text(v['label'], 'label', 100)
                choice(v['relation_kind'], RELATIONS, 'relation_kind')
                quote_refs(v, 'relation_source_block_ids', 'connector', blocks)
                connectors.append(v)
            else:
                exact_keys(v, ['id', 'kind', 'title', 'unit', 'scale', 'items'], k)
                claim(v['title'], 'bars.title', blocks, 80)
                claim(v['unit'], 'bars.unit', blocks, 20)
                choice(v['scale'], ('largest', 'total'), 'scale')
                total = 0
                for item in array(v['items'], 'bars.items', 1, 12):
                    exact_keys(item, ['label', 'value', 'value_source_block_ids', 'evidence_quote'], 'bar')
                    claim(item['label'], 'bar.label', blocks, 80)
                    n = item['value']
                    if type(n) not in (int, float) or not 0 <= n <= 1e9 or not math.isfinite(n):
                        raise FormatError('bar.valueは有限の非負数、上限1e9です')
                    quote_refs(item, 'value_source_block_ids', 'bar', blocks)
                    numbers = quoted_numbers(item['evidence_quote'], item['value_source_block_ids'], blocks)
                    try:
                        numeric_match = any(Decimal(token) == Decimal(str(n)) for token in numbers)
                    except InvalidOperation as exc:
                        raise FormatError('根拠引用の数値を解釈できません') from exc
                    if not numeric_match:
                        raise FormatError('bar.valueが根拠引用の数値に一致しません')
                    total += n
                if total <= 0:
                    raise FormatError('barsは少なくとも1件の正の値が必要です')

        for v in array(s['components'], 'components', 1, 20):
            component(v)
        pairs = set()
        for edge in connectors:
            a, b = edge['from'], edge['to']
            if a == b or a not in nodes or b not in nodes or nodes[a]['kind'] not in ('text', 'shape') or nodes[b]['kind'] not in ('text', 'shape'):
                raise FormatError('connectorは異なる実在text/shape IDへ接続します')
            if (a, b) in pairs:
                raise FormatError('同じconnector pairの重複です')
            pairs.add((a, b))


CSS = """
:root{--ink:#18324d;--navy:#142846;--muted:#50677c;--line:#d9e3ee;--blue:#245bd4;--teal:#087b71;--amber:#995616}
:root,.surface-panel,.surface-tinted,.shape:not(.form-rule),.bars,.relationship{--on:var(--ink);--on-info:var(--blue);--on-success:var(--teal);--on-pending:var(--amber);--on-muted:var(--muted)}
.surface-dark{--on:#fff;--on-info:#fff;--on-success:#9ae5d1;--on-pending:#ffcd89;--on-muted:#d2dfee}
*{box-sizing:border-box}body{margin:0;background:#edf2f7;color:var(--ink);font:16px/1.65 -apple-system,BlinkMacSystemFont,'Hiragino Kaku Gothic ProN','Yu Gothic',sans-serif;overflow-wrap:anywhere}
header,main{max-width:1200px;margin:auto;padding:20px 24px}header{display:flex;gap:20px;justify-content:space-between;align-items:flex-start}.brand{font-weight:800}nav{display:flex;gap:12px;flex-wrap:wrap}nav a{font-size:13px}
a{color:var(--blue);overflow-wrap:anywhere;text-underline-offset:4px}a:focus-visible,summary:focus-visible{outline:3px solid #f8aa44;outline-offset:4px}
.slide,.appendix{background:#fff;border:1px solid var(--line);border-radius:22px;padding:38px 42px;margin:8px 0 28px;overflow-wrap:anywhere;min-width:0}.slide h2{font-size:35px;line-height:1.35;letter-spacing:-.035em;margin:16px 0 26px}.eyebrow{font-size:12px;font-weight:800;color:var(--blue)}.slide-foot{margin-top:24px;padding-top:16px;border-top:1px solid var(--line);display:flex;justify-content:space-between;gap:14px;font-size:13px;color:var(--muted)}
.composition{display:grid;gap:20px}.component{min-width:0;max-width:100%;scroll-margin-top:18px}.group{display:grid;align-items:start}.cols-1{grid-template-columns:1fr}.cols-2{grid-template-columns:repeat(2,minmax(0,1fr))}.cols-3{grid-template-columns:repeat(3,minmax(0,1fr))}.cols-4{grid-template-columns:repeat(4,minmax(0,1fr))}.wide-left{grid-template-columns:minmax(0,1.45fr) minmax(0,1fr)}.wide-right{grid-template-columns:minmax(0,1fr) minmax(0,1.45fr)}.gap-compact{gap:12px}.gap-normal{gap:20px}.gap-wide{gap:28px}.surface-panel,.surface-dark,.surface-tinted{padding:24px;border-radius:16px;border:1px solid var(--line)}.surface-panel{background:#f8faff}.surface-dark{background:var(--navy)}.surface-tinted{background:#e8f8f4}
.text{margin:0;white-space:normal}.role-title{font-size:29px;line-height:1.4;font-weight:800}.role-heading{font-size:22px;line-height:1.4;font-weight:800}.role-body{font-size:16px}.role-caption{font-size:13px}.role-metric{font-size:64px;line-height:1.1;font-weight:850}.tone-neutral{color:var(--on)}.role-caption.tone-neutral{color:var(--on-muted)}.tone-info{color:var(--on-info)}.tone-success{color:var(--on-success)}.tone-pending{color:var(--on-pending)}
.shape{position:relative;display:flex;align-items:center;justify-content:center;padding:22px;border:1px solid var(--line);border-left:4px solid currentColor;border-radius:14px;background:#fff;min-height:100px;font-weight:750;text-align:center}.form-circle{border-radius:50%;min-height:150px;padding:38px}.form-diamond{border-radius:8px;border-width:2px;background:#f8faff}.form-diamond:before{content:'◇';font-size:28px;margin-right:10px}.form-rule{min-height:0;border:0;border-top:3px solid currentColor;border-radius:0;padding:14px 0;background:transparent}
.relationship{background:#eff8f6;border:1px solid #b8ddd4;padding:18px;border-radius:14px}.route{display:grid;grid-template-columns:minmax(0,1fr) 42px minmax(0,1fr);align-items:center;gap:12px}.endpoint{min-width:0;padding:12px;background:#fff;border:1px solid var(--line);border-radius:10px;font-weight:700}.route-arrow svg{width:40px;height:18px;color:var(--teal);display:block}.relationship-label{font-size:14px;margin:10px 0 0;color:var(--ink)}
.bars{padding:22px;background:#f8faff;border:1px solid var(--line);border-radius:16px;color:var(--ink)}.bars h3{font-size:22px;line-height:1.4;margin:0 0 12px}.bar{margin-top:18px}.bar-label{display:flex;justify-content:space-between;gap:16px}.bar-track{height:16px;background:#e0e8f1;border-radius:6px;margin-top:8px;overflow:hidden}.bar-fill{height:100%;background:var(--blue)}.bar:nth-child(2n) .bar-fill{background:var(--teal)}.scale-note{font-size:13px;color:var(--muted)}
.appendix{font-size:14px}.appendix h2{font-size:22px}.appendix .source-text,.appendix .original{white-space:pre-wrap;overflow-wrap:anywhere}.original,pre{padding:16px;background:#f6f8fc;border-radius:12px;font-size:13px;white-space:pre-wrap;overflow-wrap:anywhere;max-width:100%}code{white-space:pre-wrap;overflow-wrap:anywhere}summary{cursor:pointer;font-weight:700;padding:14px 0}.source-paragraph{border-top:1px solid var(--line);padding:16px 0}.source-id,.metadata{font-size:12px;color:var(--muted)}.full-text h1,.full-text h2{font-size:22px}.full-text h3{font-size:19px}blockquote{border-left:3px solid var(--line);padding-left:16px;margin:14px 0}.full-text li{margin:8px 0}
@media(max-width:800px){.group[class*='cols-']{grid-template-columns:1fr}.slide,.appendix{padding:28px 26px}.slide h2{font-size:30px}.role-metric{font-size:54px}}
@media(max-width:430px){header{flex-direction:column;padding:18px 16px}main{padding:0 14px 18px}.slide,.appendix{padding:26px 20px;border-radius:16px;margin-bottom:16px}.slide h2{font-size:27px}.surface-panel,.surface-dark,.surface-tinted{padding:20px}.role-title{font-size:25px}.role-heading{font-size:21px}.route{grid-template-columns:1fr}.route-arrow{justify-self:center;transform:rotate(90deg)}.slide-foot{flex-direction:column}.bars{padding:18px}}
@media print{body{background:#fff}.slide{break-inside:avoid}.slide,.appendix{box-shadow:none}main{padding:0}}
"""


def render_page(source, source_hash, blocks, body, layout, title, scope, checked_at, source_kind):
    slides = []
    for number, s in enumerate(layout['slides'], 1):
        nodes = {}

        def index(v):
            nodes[v['id']] = v
            for child in v.get('children', []):
                index(child)
        for v in s['components']:
            index(v)

        def draw(v):
            cid = f'node-{number}-{v["id"]}'
            kind = v['kind']
            if kind == 'group':
                classes = f'cols-{v["columns"]} {v["ratio"]} gap-{v["gap"]} surface-{v["surface"]}'
                return f'<div class="component group {classes}" id="{cid}">' + ''.join(draw(x) for x in v['children']) + '</div>'
            if kind in ('text', 'shape'):
                classes = f'role-{v["role"]}' if kind == 'text' else f'form-{v["form"]}'
                return f'<div class="component {kind} {classes} tone-{v["tone"]}" id="{cid}">{claim_html(v["claim"])}</div>'
            if kind == 'connector':
                a, b = nodes[v['from']], nodes[v['to']]
                start = f'<a class="endpoint" href="#node-{number}-{v["from"]}">{claim_html(a["claim"])}</a>'
                end = f'<a class="endpoint" href="#node-{number}-{v["to"]}">{claim_html(b["claim"])}</a>'
                arrow = ROLE_ARROW if v['relation_kind'] != 'association' else '<svg viewBox="0 0 70 18" aria-hidden="true"><path d="M2 9h66" fill="none" stroke="currentColor" stroke-width="2"/></svg>'
                return f'<div class="component relationship" id="{cid}"><div class="route">{start}<span class="route-arrow">{arrow}</span>{end}</div><p class="relationship-label">{RELATIONS[v["relation_kind"]]}：{escape(v["label"])}</p></div>'
            values = [x['value'] for x in v['items']]
            scale = max(values) if v['scale'] == 'largest' else sum(values)
            rows = []
            for item in v['items']:
                width = item['value'] / scale * 100
                rows.append(f'<div class="bar"><div class="bar-label"><span>{claim_html(item["label"])}</span><strong>{escape(str(item["value"]))} {claim_html(v["unit"])}</strong></div><div class="bar-track" aria-hidden="true"><div class="bar-fill" style="width:{width:.8f}%"></div></div></div>')
            note = '最大値を100%の幅として比較' if v['scale'] == 'largest' else '表示した値の合計を100%として表示'
            return f'<div class="component bars" id="{cid}"><h3>{claim_html(v["title"])}</h3><p class="scale-note">{note}</p>{"".join(rows)}</div>'

        content = ''.join(draw(v) for v in s['components'])
        slides.append(f'<section class="slide" id="slide-{number}" aria-labelledby="title-{number}"><div class="eyebrow">{number:02d} / {len(layout["slides"]):02d}</div><h2 id="title-{number}">{claim_html(s["main_message"])}</h2><div class="composition">{content}</div><footer class="slide-foot"><span>{escape(scope or "Scope不明")}</span><a href="#evidence">全文・出典と構成の理由</a></footer></section>')
    nav = ''.join(f'<a href="#slide-{i}">{i}. {escape(s["main_message"]["text"])}</a>' for i, s in enumerate(layout['slides'], 1))
    reasons = ''.join(f'<li>{i}. {escape(s["rationale"])}</li>' for i, s in enumerate(layout['slides'], 1))
    source_sections = ''.join(f'<section class="source-paragraph" id="source-{b["id"]}"><span class="source-id">{b["id"]}</span><div class="source-text">{escape(b["text"])}</div></section>' for b in blocks)
    page = f'''<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="{escape(CSP)}"><meta name="brief-source-sha256" content="{source_hash}"><meta name="brief-source-kind" content="{source_kind}"><meta name="brief-layout-schema" content="3.0"><title>{escape(title)}</title><style>{CSS}</style></head><body><header><div class="brand">{claim_html(layout['deck_title'])}</div><nav aria-label="資料内">{nav}<a href="#evidence">全文・出典</a></nav></header><main>{''.join(slides)}<aside class="appendix" id="evidence"><h2>全文・出典と構成の理由</h2><p class="metadata">{'保存済み説明の表示' if source_kind == 'saved_brief' else '今回確認した説明'} · {escape(scope or 'Scope不明')} · 確認時点：{escape(checked_at or '未確認')}</p><p class="metadata">元本文 SHA256：{source_hash}</p><ol>{reasons}</ol><details><summary>読みやすい全文</summary><article class="full-text">{body}</article></details><details><summary>元のMarkdown全文（内容を保持）</summary><div class="original" id="original-source">{escape(source)}</div></details><details><summary>表示・図・数値と出典の対応</summary><ul>{correspondence_html(layout)}</ul></details><details><summary>出典block全文</summary>{source_sections}</details></aside></main></body></html>'''
    if len(page.encode('utf-8')) > MAX_HTML_BYTES:
        raise FormatError('HTML bytes上限8MiBを超えています')
    return page


def read_regular(path, maximum):
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0)
    with os.fdopen(os.open(path, flags), 'rb') as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise FormatError('入力はregular fileだけです: ' + str(path))
        if info.st_size > maximum:
            raise FormatError('入力bytes上限超過: ' + str(path))
        data = source.read(maximum + 1)
    if len(data) > maximum:
        raise FormatError('読取中に入力bytes上限を超えました: ' + str(path))
    return data


def output_path(path):
    path = path.absolute()
    if '..' in path.parts or path.suffix.lower() != '.html':
        raise FormatError('outputは正規化した新規.htmlパスにしてください')
    for parent in reversed(path.parents):
        info = parent.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise FormatError('出力親のsymlink/非directoryは使えません: ' + str(parent))
    # Exclusive creation separately rejects existing and dangling final symlinks.
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--list-blocks', action='store_true',
                        help='print source_sha256 and the block IDs of --input as JSON, then stop')
    parser.add_argument('--layout', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--title')
    parser.add_argument('--scope', default='')
    parser.add_argument('--checked-at', default='')
    parser.add_argument('--source-kind', choices=['saved_brief', 'current_brief'], default='saved_brief')
    parser.add_argument('--base-dir', type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    if not args.list_blocks and None in (args.layout, args.output, args.title):
        parser.error('--layout, --output and --title are required')
    created = False
    target = args.output
    try:
        source = read_regular(args.input, MAX_SOURCE_BYTES)
        if args.list_blocks:
            blocks = [{'id': b['id'], 'text': b['text']} for b in source_blocks(source.decode('utf-8'))]
            print(json.dumps({'source_sha256': digest(source), 'blocks': blocks}, ensure_ascii=False, indent=2))
            return 0
        layout = parse_layout(read_regular(args.layout, MAX_LAYOUT_BYTES))
        page = render(source, layout, args.title, args.scope, args.checked_at,
                      args.base_dir, args.source_kind)
        data = page.encode('utf-8')
        target = output_path(args.output)
        with target.open('xb') as output:
            created = True
            if output.write(data) != len(data):
                raise OSError('短い書込みを検出しました')
    except (OSError, ValueError, UnicodeError, RecursionError) as error:
        prefix = f'不完全な新規HTMLが残る可能性があります: {target}: ' if created else 'HTMLを作成していません: '
        print(prefix + str(error), file=sys.stderr)
        return 2
    print(str(target))
    return 0


if __name__ == '__main__':
    sys.exit(main())
