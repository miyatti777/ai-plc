#!/usr/bin/env python3
"""Render the existing brief once, offline, without overwriting any file.

Deliberately bounded Markdown: paragraphs, ATX headings, flat lists, quotes,
fenced code, inline code/emphasis and inline links. Unsupported structures fail
before creating output; this is not a general Markdown implementation.
"""
import argparse
import hashlib
import html
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit, unquote


class FormatError(ValueError):
    pass


CSS = """
:root{color-scheme:light;--ink:#202b37;--muted:#52616f;--accent:#245e78}
*{box-sizing:border-box}
body{margin:0;background:#f4f3ef;color:var(--ink);font-family:system-ui,-apple-system,'Noto Sans JP',sans-serif;font-size:17px;line-height:1.9;overflow-wrap:anywhere}
main{max-width:840px;margin:40px auto;padding:40px 52px;background:white;border-top:5px solid var(--accent);border-radius:4px;box-shadow:0 8px 36px #202b3709}
header{border-bottom:1px solid #dfe5e8;margin-bottom:28px;padding-bottom:20px}
h1{font-size:1.7rem;line-height:1.5;margin:0 0 8px;letter-spacing:.02em}
.meta{font-size:.82rem;color:var(--muted);margin:4px 0}
article h1{font-size:1.55rem} h2,h3,h4,h5,h6{line-height:1.6;margin:2em 0 .7em;font-size:1.2rem;color:var(--accent)}
p{margin:1em 0} strong{font-weight:750;color:#172935} a{color:#1c6184;text-decoration-thickness:1px;text-underline-offset:3px}
a:focus-visible{outline:3px solid #cc7915;outline-offset:3px}
ul,ol{padding-left:1.5em} li{margin:.55em 0} blockquote{margin:1em 0;padding:2px 16px;border-left:3px solid #b1c4cc;color:var(--muted)}
code{background:#eef2f4;padding:.12em .3em;border-radius:3px;font-size:.9em;white-space:pre-wrap;overflow-wrap:anywhere}
pre{max-width:100%;overflow-x:auto;padding:16px;background:#eef2f4;border-radius:4px;line-height:1.6} pre code{padding:0;white-space:pre;overflow-wrap:normal}
@media(max-width:600px){body{font-size:16px} main{margin:0;padding:26px 20px;border-radius:0;box-shadow:none} h1{font-size:1.4rem} header{margin-bottom:22px} h2,h3,h4,h5,h6{font-size:1.13rem}}
@media print{body{background:white} main{margin:0;padding:0;box-shadow:none;border:0} a{color:inherit}}
"""


def safe_url(value, base_dir):
    """Only deliberate navigation links; never fetch linked resources."""
    value = value.strip()
    if not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise FormatError('空URLまたは制御文字を含むURLです')
    parsed = urlsplit(value)
    if parsed.scheme:
        if parsed.scheme.lower() not in {'https', 'http', 'mailto', 'file'}:
            raise FormatError('未対応/危険なURL scheme: ' + parsed.scheme)
        if parsed.scheme.lower() in {'http', 'https'} and not parsed.netloc:
            raise FormatError('ホストのないHTTP URLです')
        if parsed.scheme.lower() == 'file' and (parsed.netloc or not parsed.path.startswith('/')):
            raise FormatError('file URLはローカルの絶対パスだけにしてください')
        return value
    if value.startswith('//'):
        return 'https:' + value
    if value.startswith('#'):
        return value
    # Repository file references are based on the explicit repository directory,
    # not the temporary Markdown file or the resulting HTML directory.
    if parsed.query or parsed.fragment:
        raise FormatError('ローカルリンクのquery/fragmentは未対応です。パスだけにしてください')
    if re.search(r':\d+$', value):
        raise FormatError('ローカル行番号リンクは未対応です。通常文章を保持してください')
    decoded = unquote(value, errors='strict')
    if any(ord(c) < 32 or ord(c) == 127 for c in decoded):
        raise FormatError('ローカルパスに符号化された制御文字があります')
    return (base_dir / decoded).resolve().as_uri()


def link_label_end(text, start):
    """Match one bracket pair using the same escape/code rules as inline text."""
    pos = start + 1; depth = 1
    while pos < len(text):
        if text[pos] == '\\' and pos + 1 < len(text) and text[pos + 1] in r'\`*_{}[]()#+-.!':
            pos += 2; continue
        if text[pos] == '`':
            count = len(text[pos:]) - len(text[pos:].lstrip('`'))
            end = text.find('`' * count, pos + count)
            if end != -1: pos = end + count; continue
        if text[pos] == '[': depth += 1
        elif text[pos] == ']':
            depth -= 1
            if depth == 0: return pos
        pos += 1
    return -1


def emphasis_end(text, start, token):
    """Find a closing delimiter outside code and a nested strong span."""
    pos = start
    while pos < len(text):
        if text[pos] == '\\': pos += 2; continue
        if text[pos] == '`':
            count = len(text[pos:]) - len(text[pos:].lstrip('`'))
            end = text.find('`' * count, pos + count)
            if end != -1: pos = end + count; continue
        if token == '*' and text.startswith('**', pos):
            end = emphasis_end(text, pos + 2, '**')
            if end != -1: pos = end + 2; continue
        # Formatting delimiters inside a link destination are literal URL data.
        if text[pos] == '[':
            label_end = link_label_end(text, pos)
            if label_end != -1 and text.startswith('(', label_end + 1):
                cursor = label_end + 2; depth = 1
                while cursor < len(text) and depth:
                    if text[cursor] == '(': depth += 1
                    elif text[cursor] == ')': depth -= 1
                    cursor += 1
                if depth == 0: pos = cursor; continue
        if text.startswith(token, pos): return pos
        pos += 1
    return -1


def inline(text, base_dir):
    out = []; i = 0
    while i < len(text):
        if text[i] == '\\' and i + 1 < len(text) and text[i + 1] in r'\`*_{}[]()#+-.!':
            out.append(html.escape(text[i + 1])); i += 2; continue
        if text.startswith('![', i):
            raise FormatError('画像は未対応です。画像の説明を本文として保持してください')
        if text[i] == '`':
            count = len(text[i:]) - len(text[i:].lstrip('`'))
            token = '`' * count; end = text.find(token, i + count)
            if end != -1:
                out.append('<code>' + html.escape(text[i + count:end]) + '</code>'); i = end + count; continue
        if text[i] == '[':
            # Match this bracket pair before considering a following link target.
            # A literal [4] must not consume a later, separate [source](url).
            label_end = link_label_end(text, i)
            if label_end != -1 and text.startswith('(', label_end + 1):
                start = label_end + 2; end = start; depth = 1
                while end < len(text) and depth:
                    if text[end] == '(' : depth += 1
                    elif text[end] == ')' : depth -= 1
                    if depth: end += 1
                if depth == 0:
                    label = text[i + 1:label_end]
                    if '[' in label or '](' in label:
                        raise FormatError('入れ子のリンクは未対応です')
                    url = text[start:end]
                    if url.startswith('<') and url.endswith('>'): url = url[1:-1]
                    href = html.escape(safe_url(url, base_dir), quote=True)
                    out.append(f'<a href="{href}">' + inline(label, base_dir) + '</a>'); i = end + 1; continue
        matched = False
        if text.startswith('***', i) or text.startswith('___', i):
            raise FormatError('3重の強調記号は未対応です。本文を変更せず通常文章を返してください')
        for token, tag in [('**', 'strong'), ('__', 'strong'), ('*', 'em')]:
            if text.startswith(token, i):
                end = emphasis_end(text, i + len(token), token)
                if end > i + len(token):
                    out.append(f'<{tag}>' + inline(text[i + len(token):end], base_dir) + f'</{tag}>')
                    i = end + len(token); matched = True; break
        if matched: continue
        out.append(html.escape(text[i])); i += 1
    return ''.join(out)


def markdown_body(source, base_dir):
    lines = source.splitlines(); out = []; i = 0
    # A table delimiter can occur inside what would otherwise be a paragraph.
    in_fence = None
    for number, candidate in enumerate(lines, 1):
        marker = re.match(r'^(`{3,}|~{3,})', candidate)
        if in_fence:
            if re.fullmatch(re.escape(in_fence[0]) + '{' + str(len(in_fence)) + ',}\\s*', candidate): in_fence = None
            continue
        if marker: in_fence = marker[1]; continue
        if re.fullmatch(r'\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*', candidate):
            raise FormatError(f'{number}行: 表は未対応です')
    while i < len(lines):
        line = lines[i]
        if not line.strip(): i += 1; continue
        if line.startswith(('  ', '\t')):
            raise FormatError(f'{i+1}行: 入れ子リスト/インデントコードは未対応です')
        if re.match(r'^\s*(?:\|.*\||\[.+\]:|\[\^)', line) or re.match(r'^\s*[-|: ]+\|[-|: ]+$', line):
            raise FormatError(f'{i+1}行: 表/参照リンク/脚注は未対応です')
        fence = re.match(r'^(`{3,}|~{3,})(.*)$', line)
        if fence:
            token = fence[1]; code = []; i += 1
            while i < len(lines) and not re.fullmatch(re.escape(token[0]) + '{' + str(len(token)) + ',}\\s*', lines[i]):
                code.append(lines[i]); i += 1
            if i == len(lines): raise FormatError('コードブロックが閉じられていません')
            out.append('<pre><code>' + html.escape('\n'.join(code)) + '</code></pre>'); i += 1; continue
        heading = re.match(r'^(#{1,6})\s+(.+)$', line)
        if heading:
            level = len(heading[1]); content = re.sub(r'\s+#+\s*$', '', heading[2])
            out.append(f'<h{level}>' + inline(content, base_dir) + f'</h{level}>'); i += 1; continue
        if re.fullmatch(r'\s*(?:-{3,}|\*{3,}|_{3,})\s*', line):
            raise FormatError(f'{i+1}行: 水平線/Setext見出しは未対応です。ATX見出しを使ってください')
        item = re.match(r'^(?:([-+*])|(\d+)[.)])\s+(.+)$', line)
        if item:
            tag = 'ul' if item[1] else 'ol'; items = []; first_number = item[2]
            while i < len(lines):
                m = re.match(r'^(?:([-+*])|(\d+)[.)])\s+(.+)$', lines[i])
                if not m or ('ul' if m[1] else 'ol') != tag: break
                if re.match(r'^\[[ xX]\]\s', m[3]): raise FormatError('チェックリストは未対応です')
                value = '' if tag == 'ul' else f' value="{int(m[2])}"'
                items.append(f'<li{value}>' + inline(m[3], base_dir) + '</li>'); i += 1
            start_attr = '' if tag == 'ul' else f' start="{int(first_number)}"'
            out.append(f'<{tag}{start_attr}>' + ''.join(items) + f'</{tag}>'); continue
        if line.startswith('>'):
            quote = []
            while i < len(lines) and lines[i].startswith('>'):
                quote.append(re.sub(r'^> ?', '', lines[i])); i += 1
            out.append('<blockquote>' + markdown_body('\n'.join(quote), base_dir) + '</blockquote>'); continue
        paragraph = [line]; i += 1
        while i < len(lines) and lines[i].strip():
            if re.match(r'^(?:#{1,6}\s|[-+*]\s|\d+[.)]\s|>|`{3,}|~{3,}|\s{2,}|\|)', lines[i]): break
            if re.match(r'^\s*(?:-{3,}|={3,}|\[.+\]:|\[\^)', lines[i]):
                raise FormatError(f'{i+1}行: 未対応のMarkdown構造です')
            paragraph.append(lines[i]); i += 1
        out.append('<p>' + inline('\n'.join(paragraph), base_dir) + '</p>')
    return '\n'.join(out)


def render(source, title, scope, checked_at, base_dir):
    body = markdown_body(source, Path(base_dir).resolve())
    digest = hashlib.sha256(source.encode('utf-8')).hexdigest()
    metadata = ' · '.join(s for s in [scope, checked_at] if s)
    return f'''<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="brief-source-sha256" content="{digest}">
<title>{html.escape(title)}</title><style>{CSS}</style></head>
<body><main><header><h1>{html.escape(title)}</h1><p class="meta">{html.escape(metadata)}</p></header>
<article aria-label="説明本文">{body}</article></main></body></html>
'''


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--title', required=True)
    parser.add_argument('--scope', default='')
    parser.add_argument('--checked-at', default='')
    parser.add_argument('--base-dir', type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    try:
        if not args.base_dir.is_dir(): raise FormatError('base-dirが存在しません')
        source = args.input.read_text(encoding='utf-8')
        page = render(source, args.title, args.scope, args.checked_at, args.base_dir)
        # Render and encode completely before exclusively creating a new file.
        data = page.encode('utf-8')
        with args.output.open('xb') as output: output.write(data)
    except (OSError, ValueError, UnicodeError) as error:
        print('HTMLを保存していません: ' + str(error), file=sys.stderr)
        return 2
    print(str(args.output.resolve()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
