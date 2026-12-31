import importlib.util
from html.parser import HTMLParser
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/render_html.py'
spec = importlib.util.spec_from_file_location('brief_html', SCRIPT)
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)


class Parsed(HTMLParser):
    def __init__(self, source):
        super().__init__(); self.tags = []; self.text = []; self.links = []; self.article = False
        self.feed(source)
    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == 'article': self.article = True
        if tag == 'a': self.links.append(dict(attrs)['href'])
    def handle_endtag(self, tag):
        if tag == 'article': self.article = False
    def handle_data(self, text):
        if self.article: self.text.append(text)


class RendererTests(unittest.TestCase):
    def render(self, source, **kw):
        return renderer.render(source, kw.get('title', '説明'), 'L-1', '未確認', Path('/tmp'))

    def test_facts_order_emphasis_and_uncertainty(self):
        p = Parsed(self.render('目的は**会議準備**です。\n\n### 今、使えるもの\n\n資料が使えます。\n\n- 使う人\n- 確認する人\n\n効果は**未確認**です。'))
        self.assertEqual(''.join(p.text).replace('\n', ''), '目的は会議準備です。今、使えるもの資料が使えます。使う人確認する人効果は未確認です。')
        self.assertEqual(p.tags.count('strong'), 2)
        self.assertEqual(p.tags.count('h3'), 1)
        self.assertEqual(p.tags.count('li'), 2)

    def test_raw_html_and_title_are_text(self):
        p = Parsed(self.render('<script>alert(1)</script><img src=x onerror=alert(2)> & "日本語"', title='</title><script>evil()</script>'))
        self.assertNotIn('script', p.tags); self.assertNotIn('img', p.tags)
        self.assertIn('<script>alert(1)</script><img src=x onerror=alert(2)> & "日本語"', ''.join(p.text))

    def test_quote_code_and_literal_content(self):
        p = Parsed(self.render('> **引用**は未確認。\n\n```html\n<script>x()</script>\n```\n\n`<b>実行しない</b>`'))
        self.assertNotIn('script', p.tags); self.assertNotIn('b', p.tags)
        self.assertIn('blockquote', p.tags); self.assertIn('<script>x()</script>', ''.join(p.text))

    def test_http_and_local_links(self):
        p = Parsed(self.render('[出典](https://example.org/a_(b)?x=1&y=2) [資料](<folder/my file.md>) [連絡](mailto:person@example.org)'))
        self.assertEqual(p.links, ['https://example.org/a_(b)?x=1&y=2', (Path('/tmp')/'folder/my file.md').resolve().as_uri(), 'mailto:person@example.org'])
        self.assertEqual(''.join(p.text), '出典 資料 連絡')

    def test_literal_brackets_before_separate_links_preserve_text_and_targets(self):
        source = 'recordIds=[4]、ID[4]。 [最新の実行記録](/tmp/receipt.json) [資料](https://example.org/a_(b))'
        p = Parsed(self.render(source))
        self.assertEqual(''.join(p.text), 'recordIds=[4]、ID[4]。 最新の実行記録 資料')
        self.assertEqual(p.links, [Path('/tmp/receipt.json').resolve().as_uri(), 'https://example.org/a_(b)'])
        adjacent = Parsed(self.render('[4][資料](/tmp/a.md) [1, 2] [不明]'))
        self.assertEqual(''.join(adjacent.text), '[4]資料 [1, 2] [不明]')
        self.assertEqual(adjacent.links, [Path('/tmp/a.md').resolve().as_uri()])

    def test_real_nested_labels_and_unsafe_links_after_literal_brackets_fail(self):
        for source in ['[外 [4] のラベル](https://example.org)',
                       '[外 [内](https://example.org/a)](https://example.org/b)',
                       '[4] [危険](javascript:alert(1))']:
            with self.subTest(source=source), self.assertRaises(renderer.FormatError):
                self.render(source)

    def test_link_labels_keep_escaped_and_code_closing_brackets(self):
        p = Parsed(self.render(r'[recordIds=4\]](https://example.org/receipt) [label `]` tail](https://example.org)'))
        self.assertEqual(''.join(p.text), 'recordIds=4] label ] tail')
        self.assertEqual(p.links, ['https://example.org/receipt', 'https://example.org'])
        self.assertEqual(p.tags.count('code'), 1)

    def test_literal_brackets_inside_emphasis_before_separate_link(self):
        p = Parsed(self.render('**recordIds=[4]** *ID[4]* __[4]__ [出典](https://example.org)'))
        self.assertEqual(''.join(p.text), 'recordIds=[4] ID[4] [4] 出典')
        self.assertEqual(p.tags.count('strong'), 2)
        self.assertEqual(p.tags.count('em'), 1)
        self.assertEqual(p.links, ['https://example.org'])

    def test_encoded_local_reference_and_closing_heading_marker(self):
        p = Parsed(self.render('### 見出し ###\n\n[資料](Stock/my%20file.md)'))
        self.assertEqual(p.links, [(Path('/tmp')/'Stock/my file.md').resolve().as_uri()])
        self.assertEqual(''.join(p.text).replace('\n',''), '見出し資料')
        with self.assertRaises(renderer.FormatError): self.render('A | B\n:--- | :---\n1 | 2')
        self.assertIn('A | B\n:--- | :---', ''.join(Parsed(self.render('```\nA | B\n:--- | :---\n```')).text))
        with self.assertRaises(renderer.FormatError): self.render('[資料](/tmp/a.md:12)')

    def test_unsafe_schemes_fail(self):
        for url in ['javascript:alert(1)', 'JaVaScRiPt:alert(1)', 'data:text/html,evil', 'vbscript:x', 'http:\n//example.org', 'file://remote/a']:
            with self.subTest(url=url), self.assertRaises(renderer.FormatError): self.render(f'[根拠]({url})')

    def test_encoded_scheme_is_rejected(self):
        with self.assertRaises(renderer.FormatError): self.render('[literal](javascript&#58;alert)')

    def test_numbered_list_preserves_numbers(self):
        page = self.render('3. 三つめ\n7. 七つめ')
        self.assertIn('<ol start="3">', page); self.assertIn('<li value="7">七つめ</li>', page)

    def test_unsupported_is_explicit(self):
        for text in ['| A | B |\n|---|---|', '- 親\n  - 子', '- 親\n  継続する説明', '- [ ] 作業', '![図](https://example.org/x.png)', '[ref]: https://example.org', '```\n閉じていない', '見出し\n===', '***三重***']:
            with self.subTest(text=text), self.assertRaises(renderer.FormatError): self.render(text)

    def test_emphasis_contains_code_and_nested_emphasis(self):
        p = Parsed(self.render('**重要 `a**b` な情報**\n\n*斜体 **太字** の続き*\n\n**[資料](https://example.org/**path) と根拠**'))
        self.assertEqual(''.join(p.text).replace('\n',''), '重要 a**b な情報斜体 太字 の続き資料 と根拠')
        self.assertEqual(p.tags.count('strong'), 3)
        self.assertEqual(p.tags.count('em'), 1)
        self.assertEqual(p.links, ['https://example.org/**path'])

    def test_standalone_utf8_and_no_fetch(self):
        p = Parsed(self.render('日本語の**説明**です。'))
        self.assertNotIn('script', p.tags); self.assertNotIn('link', p.tags); self.assertNotIn('img', p.tags)
        self.assertIn('charset="utf-8"', self.render('説明'))
        self.assertIn('name="viewport"', self.render('説明'))

    def test_cli_refuses_overwrite_preserves_input_and_bad_output(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); source = root/'brief.md'; target = root/'brief.html'
            source.write_text('説明は**未確認**です。', encoding='utf-8'); original = source.read_bytes()
            args = ['--input',str(source),'--output',str(target),'--title','説明','--base-dir',str(root)]
            self.assertEqual(renderer.main(args), 0); saved = target.read_bytes()
            self.assertEqual(renderer.main(args), 2); self.assertEqual(target.read_bytes(), saved)
            self.assertEqual(source.read_bytes(), original)
            source.write_text('[x](javascript:evil)', encoding='utf-8'); target2 = root/'bad.html'; args[3]=str(target2)
            self.assertEqual(renderer.main(args), 2); self.assertFalse(target2.exists())

    def test_existing_output_symlink_is_not_followed(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); source=root/'brief.md'; source.write_text('説明'); original=root/'keep'; original.write_text('保全')
            target=root/'out.html'; target.symlink_to(original)
            self.assertEqual(renderer.main(['--input',str(source),'--output',str(target),'--title','説明']),2)
            self.assertEqual(original.read_text(),'保全')


if __name__ == '__main__': unittest.main()
