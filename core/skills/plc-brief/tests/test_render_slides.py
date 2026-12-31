"""Source retention, strict layout validation and exclusive-save contracts."""
import ast
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import hashlib
from html.parser import HTMLParser
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/render_slides.py'
sys.path.insert(0, str(SCRIPT.parent))
spec = importlib.util.spec_from_file_location('brief_slides', SCRIPT)
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)
sys.path.pop(0)


def source_fixture():
    tree = ast.parse((ROOT / 'tests/test_render_html.py').read_text())
    method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                  and n.name == 'test_facts_order_emphasis_and_uncertainty')
    call = next(n for n in ast.walk(method) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute) and n.func.attr == 'render')
    return ast.literal_eval(call.args[0])


SOURCE = source_fixture()


def c(value, ref, **kwargs):
    return {'text': value, 'source_block_ids': [ref], **kwargs}


def fixture_layout(source=SOURCE):
    def shape(cid, value, ref):
        return {'id': cid, 'kind': 'shape', 'form': 'box', 'claim': c(value, ref), 'tone': 'neutral'}
    return {'schema_version': '3.0', 'source_sha256': hashlib.sha256(source.encode('utf-8')).hexdigest(),
            'deck_title': c('会議準備の説明', 'P01'), 'slides': [
                {'id': 'purpose', 'main_message': c('目的は会議準備です。', 'P01'), 'rationale': '目的と使えるものを先に置く。',
                 'components': [{'id': 'have', 'kind': 'text', 'role': 'body', 'tone': 'neutral', 'claim': c('資料が使えます。', 'P03')}]},
                {'id': 'people', 'main_message': c('効果は未確認です。', 'P05'), 'rationale': '関わる人を並べ、未確認を見出しに置く。',
                 'components': [shape('use', '使う人', 'P04'), shape('check', '確認する人', 'P04')]}]}


class Parsed(HTMLParser):
    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.attrs = []
        self.links = []
        self.original = ''
        self.readable = ''
        self.in_original = False
        self.in_article = False
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append(tag)
        self.attrs.append((tag, attrs))
        if attrs.get('id') == 'original-source':
            self.in_original = True
        if tag == 'article':
            self.in_article = True
        if tag == 'a':
            self.links.append(attrs['href'])

    def handle_endtag(self, tag):
        if tag == 'div':
            self.in_original = False
        if tag == 'article':
            self.in_article = False

    def handle_data(self, data):
        if self.in_original:
            self.original += data
        if self.in_article:
            self.readable += data


class SlidesTests(unittest.TestCase):
    def page(self, source=SOURCE, layout=None, **kwargs):
        return renderer.render(source.encode('utf-8'), fixture_layout(source) if layout is None else layout,
                               kwargs.pop('title', '会議準備の説明'), base_dir=Path.cwd(), **kwargs)

    def call(self, args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = renderer.main(args)
        return result, out.getvalue(), err.getvalue()

    def args(self, root, source=SOURCE, layout=None):
        inp, plan, target = root/'source.md', root/'layout.json', root/'out.html'
        inp.write_bytes(source.encode('utf-8'))
        plan.write_text(json.dumps(layout if layout is not None else fixture_layout(source), ensure_ascii=False), encoding='utf-8')
        return ['--input', str(inp), '--layout', str(plan), '--output', str(target),
                '--title', '説明', '--base-dir', str(root)], inp, plan, target

    def test_normal_fixture_page_and_source_hash(self):
        self.assertEqual(hashlib.sha256(SOURCE.encode()).hexdigest(),
                         'ad3714cb7f736767fc8e8aa41db8cc2e24a4b28cb96f089c681f5aee64803db1')
        page = self.page()
        parsed = Parsed(page)
        self.assertEqual(parsed.original, SOURCE)
        self.assertEqual(parsed.readable.replace('\n', ''),
                         '目的は会議準備です。今、使えるもの資料が使えます。使う人確認する人効果は未確認です。')
        self.assertEqual(len([a for t, a in parsed.attrs if t == 'section' and a.get('class') == 'slide']), 2)
        self.assertEqual({a['id'] for t, a in parsed.attrs if a.get('id', '').startswith('source-P')},
                         {'source-P01', 'source-P02', 'source-P03', 'source-P04', 'source-P05'})
        self.assertIn('保存済み説明の表示', page)
        self.assertIn('確認時点：未確認', page)

    def test_source_bytes_crlf_bom_and_block_offsets_preserved(self):
        source = '\ufeff' + SOURCE.replace('\n', '\r\n') + '\r\n\r\n'
        page = self.page(source)
        self.assertEqual(Parsed(page).original, source)
        self.assertIn(hashlib.sha256(source.encode()).hexdigest(), page)
        blocks = renderer.source_blocks(source)
        self.assertEqual(len(blocks), 5)
        for b in blocks:
            self.assertEqual(source[b['start']:b['end']], b['text'])
            self.assertEqual(hashlib.sha256(b['text'].encode()).hexdigest(), b['sha256'])

    def test_fence_blank_line_stays_in_one_block(self):
        source = '最初\r\n\r\n```text\r\n内容\r\n\r\n続き\r\n```\r\n\r\n最後'
        blocks = renderer.source_blocks(source)
        self.assertEqual(len(blocks), 3)
        self.assertEqual(blocks[1]['text'], '```text\r\n内容\r\n\r\n続き\r\n```')

    def test_original_links_and_readable_text_match_plain_page(self):
        source = SOURCE + '\n\n[資料](<folder/my file.md>) [根拠](https://example.org/a_(b)?x=1&y=2)'
        parsed = Parsed(self.page(source))
        self.assertEqual(parsed.original, source)
        self.assertIn((Path.cwd()/'folder/my file.md').resolve().as_uri(), parsed.links)
        self.assertIn('https://example.org/a_(b)?x=1&y=2', parsed.links)
        from render_html import render as plain
        plain_page = Parsed(plain(source, '説明', '', '', Path.cwd()))
        self.assertEqual(parsed.readable, plain_page.readable)
        self.assertEqual([u for u in parsed.links if not u.startswith('#')], plain_page.links)

    def test_plain_payload_escaped_no_active_tags_or_attributes(self):
        payload = '</title><script>x()</script><svg onload="evil()"><foreignObject>x</foreignObject></svg>'
        layout = fixture_layout()
        layout['slides'][0]['main_message']['text'] = payload[:80]
        layout['slides'][0]['components'][0]['claim']['text'] = payload
        layout['slides'][1]['components'][0]['claim']['text'] = '<img src=x onerror="evil()">'
        parsed = Parsed(self.page(layout=layout, title='</title><script>x()</script>'))
        self.assertNotIn('script', parsed.tags)
        self.assertNotIn('img', parsed.tags)
        self.assertNotIn('foreignobject', parsed.tags)
        self.assertFalse(any(k.startswith('on') for _, a in parsed.attrs for k in a))

    def test_offline_csp_metadata_and_focus(self):
        layout = fixture_layout()
        page = self.page(layout=layout, scope='L-1', checked_at='2026-01-10T14:28:55+09:00', source_kind='current_brief')
        parsed = Parsed(page)
        self.assertIn('今回確認した説明', page)
        self.assertIn(':focus-visible', page)
        self.assertIn('2026-01-10T14:28:55+09:00', page)
        self.assertEqual(next(a['content'] for t, a in parsed.attrs
                              if a.get('http-equiv') == 'Content-Security-Policy'), renderer.CSP)
        for tag in ['script', 'link', 'img', 'iframe', 'object', 'embed', 'foreignobject']:
            self.assertNotIn(tag, parsed.tags)
        self.assertFalse(any('src' in a or 'srcset' in a for _, a in parsed.attrs))

    def test_invalid_layout_cases_refuse_before_save_keep_inputs(self):
        changes = [
            ('hash', lambda x: x.update(source_sha256='0'*64)),
            ('version bool', lambda x: x.update(schema_version=True)),
            ('unknown root', lambda x: x.update(style='x')),
            ('slides type', lambda x: x.update(slides=True)),
            ('slide missing', lambda x: x['slides'][0].pop('main_message')),
            ('slide key', lambda x: x['slides'][0].update(onclick='x')),
            ('duplicate slides', lambda x: x['slides'][1].update(id='purpose')),
            ('id', lambda x: x['slides'][0].update(id='../../path')),
            ('empty title', lambda x: x['slides'][0]['main_message'].update(text=' ')),
            ('long title', lambda x: x['slides'][0]['main_message'].update(text='a'*81)),
            ('empty refs', lambda x: x['slides'][0]['main_message'].update(source_block_ids=[])),
            ('bool ref', lambda x: x['slides'][0]['main_message'].update(source_block_ids=[True])),
            ('unknown ref', lambda x: x['slides'][0]['main_message'].update(source_block_ids=['P99'])),
            ('duplicate refs', lambda x: x['slides'][0]['main_message'].update(source_block_ids=['P01', 'P01'])),
            ('unknown claim key', lambda x: x['slides'][0]['main_message'].update(accent_lines=[0])),
            ('strong phrase missing', lambda x: x['slides'][0]['main_message'].update(strong_phrases=['無い語'])),
            ('no components', lambda x: x['slides'][0].update(components=[])),
            ('component type', lambda x: x['slides'][0].update(components=[True])),
            ('duplicate component', lambda x: x['slides'][1]['components'][1].update(id='use')),
            ('old version', lambda x: x.update(schema_version='2.0')),
        ]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for name, change in changes:
                with self.subTest(name=name):
                    layout = fixture_layout(); change(layout)
                    args, inp, plan, target = self.args(root, layout=layout)
                    originals = (inp.read_bytes(), plan.read_bytes())
                    code, _, err = self.call(args)
                    self.assertEqual(code, 2, name)
                    self.assertIn('HTMLを作成していません', err)
                    self.assertFalse(target.exists())
                    self.assertEqual((inp.read_bytes(), plan.read_bytes()), originals)

    def test_json_duplicate_nonfinite_bad_syntax_bom_and_depth(self):
        valid = json.dumps(fixture_layout()).encode()
        samples = [b'{"schema_version":"3.0","schema_version":"3.0"}',
                   valid.replace(b'"id": "purpose"', b'"id": "purpose", "id": "other"'),
                   b'{"x":NaN}', b'{"x":Infinity}', b'{"x":-Infinity}',
                   valid+b' trailing', b'\xef\xbb\xbf'+valid, b'\xff', b'['*17+b'0'+b']'*17]
        for data in samples:
            with self.subTest(data=data[:40]), self.assertRaises((ValueError, UnicodeError)):
                renderer.parse_layout(data)

    def test_size_count_and_string_limits(self):
        for count in [0, 9]:
            layout = fixture_layout()
            layout['slides'] = [deepcopy(layout['slides'][0]) for _ in range(count)]
            for i, s in enumerate(layout['slides']):
                s['id'] = f'slide{i}'
            with self.assertRaises(renderer.FormatError): self.page(layout=layout)
        for source in ['a'*(renderer.MAX_SOURCE_BYTES+1), '\n\n'.join(['a']*1001)]:
            with self.assertRaises(renderer.FormatError): self.page(source)
        with self.assertRaises(renderer.FormatError): renderer.parse_layout(b' '* (renderer.MAX_LAYOUT_BYTES+1))
        with patch.object(renderer, 'MAX_HTML_BYTES', 10), self.assertRaises(renderer.FormatError): self.page()
        for value in ['', ' ', 'a'*81, 'title\x00', 'x\u202ey']:
            with self.assertRaises(renderer.FormatError): self.page(title=value)

    def test_source_controls_layout_bidi_unsafe_urls_unsupported_markdown(self):
        for suffix in ['\x00', '\x01', '\x7f', '\n\n[x](javascript:evil)',
                       '\n\n[x](data:text/html,x)', '\n\n[x](file://remote/a)',
                       '\n\n[x](a%00b)', '\n\n[x](javascript&#58;evil)',
                       '\n\n| A | B |\n|---|---|', '\n\n```\n未閉鎖']:
            with self.subTest(suffix=suffix), self.assertRaises(renderer.FormatError): self.page(SOURCE+suffix)
        for suffix in ['\x00', '\x1f', '\x7f', '\u202e', '\u2066', '\u061c']:
            layout = fixture_layout(); layout['slides'][1]['components'][0]['claim']['text'] += suffix
            with self.assertRaises(renderer.FormatError): self.page(layout=layout)

    def test_cli_new_save_then_overwrite_and_input_targets_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            args, inp, plan, target = self.args(root)
            before = (inp.read_bytes(), plan.read_bytes())
            code, out, err = self.call(args)
            self.assertEqual((code, err), (0, ''))
            self.assertEqual(out.strip(), str(target))
            saved = target.read_bytes()
            self.assertEqual(Parsed(saved.decode()).original, SOURCE)
            self.assertEqual(self.call(args)[0], 2)
            self.assertEqual(target.read_bytes(), saved)
            for existing in [inp, plan]:
                args[5] = str(existing)
                self.assertEqual(self.call(args)[0], 2)
            self.assertEqual((inp.read_bytes(), plan.read_bytes()), before)

    def test_cli_subprocess_success_and_bad_json_exit_two(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve(); args, inp, plan, target = self.args(root)
            result = subprocess.run([sys.executable, '-B', str(SCRIPT)] + args, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            args[5] = str(root/'bad.html'); plan.write_bytes(b'{"x":NaN}')
            result = subprocess.run([sys.executable, '-B', str(SCRIPT)] + args, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertFalse((root/'bad.html').exists())

    def test_cli_file_limits_nonregular_and_invalid_utf8_no_output(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve(); args, inp, plan, target = self.args(root)
            for data in [b'\xff', b'\x00', b'x'*(renderer.MAX_SOURCE_BYTES+1)]:
                inp.write_bytes(data)
                self.assertEqual(self.call(args)[0], 2)
                self.assertFalse(target.exists())
            args[1] = str(root)
            self.assertEqual(self.call(args)[0], 2)
            args, inp, plan, target = self.args(root)
            plan.write_bytes(b' '*(renderer.MAX_LAYOUT_BYTES+1))
            self.assertEqual(self.call(args)[0], 2)
            self.assertFalse(target.exists())

    def test_existing_dangling_symlink_parent_and_input_symlinks_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve(); args, inp, plan, target = self.args(root)
            keep = root/'keep.html'; keep.write_text('保全', encoding='utf-8')
            for destination in [keep, root/'absent.html']:
                target.symlink_to(destination)
                self.assertEqual(self.call(args)[0], 2)
                self.assertTrue(target.is_symlink())
                self.assertEqual(keep.read_text(), '保全')
                target.unlink()
            parent = root/'parent'; parent.mkdir(); alias = root/'alias'; alias.symlink_to(parent, target_is_directory=True)
            args[5] = str(alias/'new.html')
            self.assertEqual(self.call(args)[0], 2)
            self.assertFalse((parent/'new.html').exists())
            args[5] = str(target)
            source_alias = root/'source-alias.md'; source_alias.symlink_to(inp)
            args[1] = str(source_alias)
            self.assertEqual(self.call(args)[0], 2)
            self.assertFalse(target.exists())

    def test_exclusive_creation_race_keeps_other_writer_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve(); args, inp, plan, target = self.args(root)
            validate = renderer.output_path
            def race(path):
                result = validate(path)
                result.write_bytes(b'other writer')
                return result
            with patch.object(renderer, 'output_path', side_effect=race):
                self.assertEqual(self.call(args)[0], 2)
            self.assertEqual(target.read_bytes(), b'other writer')

    def test_write_failure_reports_partial_new_path(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve(); args, inp, plan, target = self.args(root)
            before = (inp.read_bytes(), plan.read_bytes())
            real_open = Path.open
            class BrokenWrite:
                def __init__(self, fp): self.fp = fp
                def __enter__(self): return self
                def __exit__(self, *exc): self.fp.close()
                def write(self, data):
                    self.fp.write(data[:32]); self.fp.flush()
                    raise OSError('simulated write failure')
            def broken(path, mode, *a, **kw): return BrokenWrite(real_open(path, mode, *a, **kw))
            with patch.object(Path, 'open', broken):
                code, _, err = self.call(args)
            self.assertEqual(code, 2)
            self.assertIn('不完全な新規HTML', err)
            self.assertIn(str(target), err)
            self.assertEqual(target.stat().st_size, 32)
            self.assertEqual((inp.read_bytes(), plan.read_bytes()), before)

    def test_short_write_and_close_failure_are_not_success(self):
        for failure in ['short_write', 'close']:
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as td:
                root = Path(td).resolve(); args, inp, plan, target = self.args(root)
                real_open = Path.open
                class BrokenIO:
                    def __init__(self, fp): self.fp = fp
                    def __enter__(self): return self
                    def write(self, data):
                        return self.fp.write(data[:12] if failure == 'short_write' else data)
                    def __exit__(self, *exc):
                        self.fp.close()
                        if failure == 'close': raise OSError('simulated close failure')
                def broken(path, mode, *a, **kw): return BrokenIO(real_open(path, mode, *a, **kw))
                with patch.object(Path, 'open', broken): code, _, err = self.call(args)
                self.assertEqual(code, 2)
                self.assertIn('不完全な新規HTML', err)
                self.assertTrue(target.is_file())


def bars_layout(source=None):
    """Visual schema example, not a mandatory slide template."""
    source = source or '候補は資料Aが12件、資料Bが4件です。\n\n条件を確認し、成立なら資料Aへ、不成立なら資料Bへ分かれます。\n\n効果は未確認です。'
    def label(cid, value, ref='P01', form='box'):
        return {'id': cid, 'kind': 'shape', 'form': form, 'claim': c(value, ref), 'tone': 'info'}
    bars = {'id': 'counts', 'kind': 'bars', 'title': c('候補の件数', 'P01'), 'unit': c('件', 'P01'), 'scale': 'total', 'items': [
        {'label': c('資料A', 'P01'), 'value': 12, 'value_source_block_ids': ['P01'], 'evidence_quote': '資料Aが12件'},
        {'label': c('資料B', 'P01'), 'value': 4, 'value_source_block_ids': ['P01'], 'evidence_quote': '資料Bが4件'}]}
    return source, {'schema_version': '3.0', 'source_sha256': renderer.digest(source.encode()), 'deck_title': c('候補の比較', 'P01'), 'slides': [
        {'id': 'comparison', 'main_message': c('資料Aと資料Bを比較する', 'P01'), 'rationale': '件数の比較が今回の主題なので、1枚に集約し実数値の棒を置く。', 'components': [
            {'id': 'row', 'kind': 'group', 'arrangement': 'grid', 'columns': 2, 'ratio': 'wide-right', 'gap': 'wide', 'surface': 'none', 'children': [label('a', '資料A'), bars]},
            {'id': 'unknown', 'kind': 'text', 'role': 'body', 'tone': 'pending', 'claim': c('効果は未確認です。', 'P03')}]}]}


class LayoutTests(unittest.TestCase):
    def page(self, layout=None, source=None):
        default_source, default_layout = bars_layout()
        return renderer.render((source or default_source).encode(), layout or default_layout, '候補の比較', checked_at='2026-01-10 JST', base_dir=ROOT)

    def test_full_source_literal_record_ids_before_link_is_preserved(self):
        source, _ = bars_layout()
        source += '\n\nrecordIds=[4]、ID[4]が返りました。[実行記録](https://example.org/receipt)'
        _, layout = bars_layout(source)
        page = self.page(layout, source)
        self.assertEqual(Parsed(page).original, source)
        self.assertIn('recordIds=[4]、ID[4]が返りました。<a href="https://example.org/receipt">実行記録</a>', page)
        self.assertIn('元本文 SHA256：' + layout['source_sha256'], page)

    def branch(self):
        source, layout = bars_layout()
        nodes = [{'id': cid, 'kind': 'shape', 'form': 'diamond' if cid == 'decision' else 'circle', 'claim': c(label, 'P02'), 'tone': 'neutral'} for cid, label in [('decision', '条件を確認'), ('yes', '成立なら資料A'), ('no', '不成立なら資料B')]]
        for end, label in [('yes', '成立'), ('no', '不成立')]:
            nodes.append({'id': 'edge-' + end, 'kind': 'connector', 'from': 'decision', 'to': end, 'label': label, 'relation_kind': 'condition', 'relation_source_block_ids': ['P02'], 'evidence_quote': '成立なら資料Aへ、不成立なら資料Bへ分かれます。'})
        layout['slides'].append({'id': 'branch', 'main_message': c('条件で行き先を分ける', 'P02'), 'rationale': '根拠にある2分岐を描く。比較の次に判断条件を説明する。', 'components': nodes})
        return source, layout

    def test_one_slide_distribution_scaled_from_actual_data(self):
        source, layout = bars_layout(); page = self.page(layout)
        self.assertEqual(page.count('class="slide"'), 1)
        self.assertIn('width:75.00000000%', page); self.assertIn('width:25.00000000%', page)
        self.assertIn('表示した値の合計を100%', page)
        self.assertEqual(Parsed(page).original, source)
        self.assertIn('元本文 SHA256：' + layout['source_sha256'], page)
        self.assertIn('wide-right', page)

    def test_real_branch_and_arbitrary_slide_order(self):
        source, layout = self.branch(); layout['slides'].reverse(); page = self.page(layout)
        self.assertLess(page.index('条件で行き先を分ける'), page.index('資料Aと資料Bを比較する'))
        self.assertIn('条件付き分岐：成立', page); self.assertIn('条件付き分岐：不成立', page)
        self.assertIn('href="#node-1-no"', page)
        self.assertEqual(Parsed(page).original, source)

    def test_nonadjacent_reverse_relationship_is_preserved(self):
        source, layout = self.branch(); edge = layout['slides'][1]['components'][-1]
        edge.update({'from': 'no', 'to': 'decision', 'relation_kind': 'association'})
        page = self.page(layout); self.assertIn('関連：不成立', page)
        self.assertIn('no → decision', page)  # appendix explicit orientation; visual line is non-directional

    def test_count_bound_and_optional_graph(self):
        source, layout = bars_layout(); single = layout['slides'][0]
        for count in (1, 2, 5, 8):
            plan = deepcopy(layout); plan['slides'] = [dict(deepcopy(single), id='s' + str(i)) for i in range(count)]
            self.assertEqual(self.page(plan).count('class="slide"'), count)
        for count in (0, 9):
            plan = deepcopy(layout); plan['slides'] = [dict(deepcopy(single), id='s' + str(i)) for i in range(count)]
            with self.assertRaises(renderer.FormatError): self.page(plan)

    def test_label_payload_escape_and_no_active_resources(self):
        _, plan = bars_layout(); plan['slides'][0]['components'][1]['claim'] = c('<script>x()</script> & <img src=x>', 'P03')
        page = self.page(plan); parsed = Parsed(page)
        self.assertNotIn('script', parsed.tags); self.assertNotIn('img', parsed.tags)
        self.assertIn('&lt;script&gt;', page)
        self.assertFalse(any(k.lower().startswith('on') for _, attrs in parsed.attrs for k in attrs))

    def test_unknown_keys_kinds_bad_types_and_sources_rejected(self):
        _, default = bars_layout()
        changes = [lambda p: p.update(css='x'), lambda p: p['slides'][0].update(kind='hero'),
                   lambda p: p['slides'][0]['components'][0].update(columns=True),
                   lambda p: p['slides'][0]['components'][0].update(ratio='rawCSS'),
                   lambda p: p['slides'][0]['components'][0].update(surface='url(x)'),
                   lambda p: p['slides'][0]['components'][1].update(kind='rawHTML'),
                   lambda p: p['slides'][0]['components'][1]['claim'].update(source_block_ids=['P999']),
                   lambda p: p.update(source_sha256='0' * 64)]
        for mutate in changes:
            with self.subTest(mutate=mutate):
                plan = deepcopy(default); mutate(plan)
                with self.assertRaises(renderer.FormatError): self.page(plan)

    def test_chart_rejects_fabricated_nonfinite_negative_bool_zero_and_bad_quotes(self):
        _, default = bars_layout()
        for value in (999, -1, True, float('nan'), float('inf'), 1e10, 10**1000):
            plan = deepcopy(default); plan['slides'][0]['components'][0]['children'][1]['items'][0]['value'] = value
            with self.subTest(value=value), self.assertRaises(renderer.FormatError): self.page(plan)
        plan = deepcopy(default); items = plan['slides'][0]['components'][0]['children'][1]['items']
        for item in items: item.update(value=0, evidence_quote='候補は資料Aが12件、資料Bが4件です。')
        with self.assertRaises(renderer.FormatError): self.page(plan)
        plan = deepcopy(default); plan['slides'][0]['components'][0]['children'][1]['items'][0]['evidence_quote'] = '架空の12件'
        with self.assertRaises(renderer.FormatError): self.page(plan)
        with self.assertRaises(renderer.FormatError): self.page(renderer.parse_layout(json.dumps(default).replace('"value": 12', '"value": 1e999').encode()))

    def test_numeric_labels_preserve_integer_and_decimal_precision(self):
        for literal, value in [('123456789', 123456789), ('0.123456789012345', 0.123456789012345)]:
            source = f'候補は資料Aが{literal}件、資料Bが4件です。\n\n条件を確認し、成立なら資料Aへ、不成立なら資料Bへ分かれます。\n\n効果は未確認です。'
            _, plan = bars_layout(source)
            item = plan['slides'][0]['components'][0]['children'][1]['items'][0]
            item.update(value=value, evidence_quote=f'資料Aが{literal}件')
            page = self.page(plan, source)
            self.assertIn('<strong>' + literal + ' 件</strong>', page)
        # Float rounding must not silently treat a nearby, distinct source
        # decimal as the same value merely because float(token) matches.
        source = '候補は資料Aが0.1234567890123456789件、資料Bが4件です。\n\n条件を確認し、成立なら資料Aへ、不成立なら資料Bへ分かれます。\n\n効果は未確認です。'
        _, plan = bars_layout(source)
        item = plan['slides'][0]['components'][0]['children'][1]['items'][0]
        item.update(value=0.1234567890123456789, evidence_quote='資料Aが0.1234567890123456789件')
        with self.assertRaises(renderer.FormatError): self.page(plan, source)

    def test_missing_duplicate_and_invalid_connector_targets(self):
        _, default = self.branch()
        for change in ({'to': 'missing'}, {'to': 'decision'}, {'to': 'edge-yes'}, {'relation_kind': 'causes'}, {'evidence_quote': '架空関係'}):
            plan = deepcopy(default); plan['slides'][1]['components'][-1].update(change)
            with self.subTest(change=change), self.assertRaises(renderer.FormatError): self.page(plan)
        plan = deepcopy(default); plan['slides'][1]['components'].append(deepcopy(plan['slides'][1]['components'][0]))
        with self.assertRaises(renderer.FormatError): self.page(plan)
        plan = deepcopy(default); e = deepcopy(plan['slides'][1]['components'][-1]); e['id'] = 'duplicate-pair'; plan['slides'][1]['components'].append(e)
        with self.assertRaises(renderer.FormatError): self.page(plan)

    def test_unrepresentable_evidence_exponent_is_format_error(self):
        literal = '1e999999999999999999999999'
        source = f'候補は資料Aが{literal}件、資料Bが4件です。\n\n条件を確認し、成立なら資料Aへ、不成立なら資料Bへ分かれます。\n\n効果は未確認です。'
        _, plan = bars_layout(source)
        item = plan['slides'][0]['components'][0]['children'][1]['items'][0]
        item.update(value=12, evidence_quote=f'資料Aが{literal}件')
        with self.assertRaises(renderer.FormatError): self.page(plan, source)

    def test_group_depth_and_component_count_are_bounded(self):
        _, plan = bars_layout(); root = plan['slides'][0]['components'][0]; root['children'] = [plan['slides'][0]['components'][1]]
        for _ in range(5):
            child = deepcopy(root); root['children'] = [child]; root = child; root['id'] += 'x'
        with self.assertRaises(renderer.FormatError): self.page(plan)

    def test_parse_rejects_duplicate_keys_and_excess_nesting(self):
        with self.assertRaises(renderer.FormatError): renderer.parse_layout(b'{"schema_version":"3.0","schema_version":"2.0"}')
        with self.assertRaises(renderer.FormatError): renderer.parse_layout(json.dumps({'schema_version': '3.0', 'extra': [[[[[[[[[[[[[[[[[[]]]]]]]]]]]]]]]]]] }).encode())

    def test_cli_new_save_then_existing_and_invalid_input_leave_old_file(self):
        source, plan = bars_layout()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d).resolve(); src = path / 'source.md'; data = path / 'layout.json'; out = path / 'out.html'
            src.write_text(source); data.write_text(json.dumps(plan))
            args = ['--input', str(src), '--layout', str(data), '--output', str(out), '--title', '候補の比較', '--base-dir', str(ROOT)]
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(renderer.main(args), 0); old = out.read_bytes()
                self.assertEqual(renderer.main(args), 2); self.assertEqual(out.read_bytes(), old)
                plan['schema_version'] = '9.0'; data.write_text(json.dumps(plan)); args[5] = str(path / 'new.html')
                self.assertEqual(renderer.main(args), 2); self.assertFalse((path / 'new.html').exists())

    def test_colours_follow_the_nearest_surface(self):
        """Text on a light panel inside a dark surface must not inherit the dark palette."""
        css = renderer.CSS
        self.assertNotRegex(css, r'\.surface-dark [.a]')
        light = css.index(':root,.surface-panel,.surface-tinted,.shape:not(.form-rule),.bars,.relationship{--on:')
        self.assertLess(light, css.index('.surface-dark{--on:#fff'))
        for tone in renderer.TONES:
            self.assertRegex(css, r'\.tone-' + tone + r'\{color:var\(--on')

    def test_quoted_number_formats(self):
        cases = [('１２', 12, True), ('1,200', 1200, True), ('１，２００', 1200, True), ('3,5', 35, False),
                 ('3,5', 5, False), ('1,20', 120, False), ('1.2.3', 1.2, False), ('10²', 102, False)]
        for literal, value, ok in cases:
            source = f'候補は資料Aが{literal}件、資料Bが4件です。\n\n条件を確認する。\n\n効果は未確認です。'
            _, plan = bars_layout(source)
            plan['slides'][0]['components'][0]['children'][1]['items'][0].update(value=value, evidence_quote=f'資料Aが{literal}件')
            with self.subTest(literal=literal, value=value):
                if ok:
                    self.page(plan, source)
                else:
                    with self.assertRaises(renderer.FormatError): self.page(plan, source)
        source = 'It took 12.\n\n資料Bが4件です。\n\n効果は未確認です。'
        _, plan = bars_layout(source)
        items = plan['slides'][0]['components'][0]['children'][1]['items']
        items[0].update(evidence_quote='It took 12.'); items[1].update(value_source_block_ids=['P02'])
        self.page(plan, source)

    def test_list_blocks_prints_ids_and_hash_without_saving(self):
        source, _ = bars_layout()
        with tempfile.TemporaryDirectory() as d:
            src = Path(d).resolve() / 'source.md'; src.write_text(source, encoding='utf-8')
            out = io.StringIO()
            with redirect_stdout(out): self.assertEqual(renderer.main(['--input', str(src), '--list-blocks']), 0)
            data = json.loads(out.getvalue())
            self.assertEqual(data['source_sha256'], renderer.digest(source.encode()))
            self.assertEqual([b['id'] for b in data['blocks']], ['P01', 'P02', 'P03'])
            self.assertEqual([x.name for x in Path(d).iterdir()], ['source.md'])
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit): renderer.main(['--input', str(src)])


    def numeric(self, literal, quote, value):
        source = f'資料Aは{literal}です。Aは{literal}。\n\n資料B\n\n効果は未確認です。'
        _, plan = bars_layout(source)
        for item in plan['slides'][0]['components'][0]['children'][1]['items']:
            item.update(value=value, evidence_quote=quote)
        try:
            self.page(plan, source)
        except renderer.FormatError:
            return False
        return True

    def test_quote_cut_inside_a_number_is_rejected(self):
        for literal, quote, value in [('12件', '2件', 2), ('12件', 'Aは1', 1), ('1,200件', '200件', 200), ('1,200件', 'Aは1', 1),
                                      ('3,5件', '5件', 5), ('0.5件', '5件', 5), ('１２件', '２件', 2), ('-5件', '5件', 5),
                                      ('−5件', '−5件', 5), ('10³件', '10³件', 10), ('5½件', '5½件', 5), ('1e3.5件', '1e3.5件', 1)]:
            with self.subTest(literal=literal, quote=quote):
                self.assertFalse(self.numeric(literal, quote, value))
        for literal, quote, value in [('12件', '12', 12), ('1,200件', '1,200件', 1200), ('１，２３４．５件', '１，２３４．５', 1234.5), ('0.5件', 'Aは0.5', 0.5)]:
            with self.subTest(literal=literal, quote=quote):
                self.assertTrue(self.numeric(literal, quote, value))

    def test_only_numbers_inside_the_quote_are_used(self):
        literal = '12件と2件'
        for quote, value, ok in [('12件', 2, False), ('と2件', 12, False), ('12件', 12, True), ('2件', 2, True), ('2件', 12, False)]:
            with self.subTest(quote=quote, value=value):
                self.assertEqual(self.numeric(literal, quote, value), ok)

    def test_every_object_rejects_unknown_and_missing_keys(self):
        source, layout = self.branch()
        paths = []
        def walk(value, path):
            if isinstance(value, dict): paths.append((path, sorted(value)))
            for key, child in (value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()):
                walk(child, path + (key,))
        walk(layout, ())
        def at(plan, path):
            for key in path: plan = plan[key]
            return plan
        self.page(layout)
        self.assertGreater(len(paths), 20)
        for path, keys in paths:
            for key in keys + [None]:
                plan = deepcopy(layout)
                if key is None: at(plan, path)['extra'] = 1
                else: del at(plan, path)[key]
                with self.subTest(path=path, key=key), self.assertRaises(renderer.FormatError): self.page(plan)
        for path, keys in paths:
            for key in set(keys) & {'tone', 'role', 'form', 'scale', 'gap', 'arrangement', 'ratio', 'surface', 'kind', 'relation_kind'}:
                for bad in ('x', True, None, ['info']):
                    plan = deepcopy(layout); at(plan, path)[key] = bad
                    with self.subTest(path=path, key=key, bad=bad), self.assertRaises(renderer.FormatError): self.page(plan)

    def test_claim_text_limits_and_strong_phrases(self):
        def plan(value, **kwargs):
            _, layout = bars_layout(); layout['slides'][0]['components'][1]['claim'] = c(value, 'P03', **kwargs); return layout
        for value in ('a' * 241, '\n'.join('a' * 9), 'a\n\nb', 'a\tb', 'a\rb'):
            with self.subTest(value=value), self.assertRaises(renderer.FormatError): self.page(plan(value))
        for field in ('deck_title', 'main_message'):
            _, layout = bars_layout(); (layout if field == 'deck_title' else layout['slides'][0])[field]['text'] = 'a\nb\nc\nd'
            with self.subTest(field=field), self.assertRaises(renderer.FormatError): self.page(layout)
        for value, strong in [('同じ同じ', ['同じ']), ('重なる語', ['重なる', 'なる語']), ('abcde', list('abcde')), ('語', '語'), ('語', [1]), ('語', [''])]:
            with self.subTest(strong=strong), self.assertRaises(renderer.FormatError): self.page(plan(value, strong_phrases=strong))
        page = self.page(plan('大事な<b>語\n次の行', strong_phrases=['<b>語']))
        self.assertIn('大事な<strong>&lt;b&gt;語</strong><br>次の行', page)


if __name__ == '__main__':
    unittest.main()
