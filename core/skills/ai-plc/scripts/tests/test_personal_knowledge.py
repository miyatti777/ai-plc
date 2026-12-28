"""Synthetic unit/integration cases for the core, not an end-to-end run.
All filesystem input is generated here and removed by TemporaryDirectory.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import contextlib
import copy
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # .claude/skills/ai-plc/scripts
import personal_knowledge as pk

NOW = datetime.now(timezone.utc)
ACTIONS = ("initialize", "recover", "upsert", "change", "correct", "withdraw", "forget", "select")


@contextlib.contextmanager
def later_words(word):
    """The word check of a later version, which lists one more word."""
    grown = {name: re.compile(getattr(pk, name).pattern + '|' + word, re.I) for name in ('SENSITIVE', '_SECRET')}
    pk._hits.cache_clear()
    try:
        with patch.multiple(pk, **grown):
            yield
    finally:
        pk._hits.cache_clear()


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="aiplc-synthetic-core-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.policy = pk.Policy(str(self.root), "synthetic-owner", "synthetic-consult",
                                (NOW-timedelta(days=1)).isoformat(), (NOW+timedelta(days=20)).isoformat(),
                                "synthetic-test-permission", ACTIONS, "synthetic-ai", 7)
        self.caller = pk.Caller("synthetic-owner", "owner_private", "synthetic-consult", "synthetic-ai")
        self.store = pk.Store(self.policy, self.caller, clock=lambda: NOW)
        self.store.initialize()

    def event(self, value="blue", source_id="event-1", **overrides):
        event = {"key": "synthetic.preference", "value": value, "kind": "preference", "risk": "low",
                 "interpretation": "synthetic color preference", "confirmation": "explicit",
                 "purposes": [self.policy.purpose], "source": {"id": source_id, "author_id": self.policy.owner_id,
                 "subject": "owner", "nature": "assertion", "original": "I prefer " + value,
                 "location": "synthetic-message/1", "date_precision": "exact", "observed_at": NOW.isoformat()}}
        event.update(overrides)
        return event

    def expect(self, code, callback):
        with self.assertRaises(pk.KnowledgeError) as caught:
            callback()
        self.assertEqual(code, str(caught.exception))

    def all_text(self):
        return "".join(p.read_text() for p in self.root.iterdir() if p.is_file())

    def test_candidate_reappearance_does_not_duplicate(self):
        e=self.event();e['source']['nature']='repost'
        first=self.store.apply(e);e['source']['id']='event-2'
        self.assertEqual('duplicate',self.store.apply(e)['status'])
        self.assertEqual(first['revision'],self.store.select()['revision'])

    def test_unexpected_extraction_fields_never_copy_private_text(self):
        e=self.event();e['source']['extra_private']='synthetic-unapproved-extra'
        self.expect('source_fields_mismatch',lambda:self.store.apply(e))
        self.assertNotIn('synthetic-unapproved-extra',self.all_text())
        e=self.event(unapproved_text='synthetic-unapproved-extra')
        self.expect('event_fields_mismatch',lambda:self.store.apply(e))

    def test_boolean_version_not_confirmed_version(self):
        self.store.apply(self.event())
        self.expect('version_conflict',lambda:self.store.apply(self.event('red','event-2',action='change',replaces_version=True)))

    def test_unknown_source_date_is_not_fabricated(self):
        e=self.event();e['source'].update(date_precision='unknown',observed_at=None)
        self.store.apply(e)
        self.assertIsNone(self.store.select()['records'][0]['source']['observed_at'])
        e=self.event(source_id='event-2');e['source']['date_precision']='unknown'
        self.expect('source_date_precision_mismatch',lambda:self.store.apply(e))

    def test_sensitive_pattern_in_each_persisted_field_is_rejected(self):
        for field in ['interpretation','value','location']:
            e=self.event();fragment='password synthetic-unapproved-'+field
            if field=='location':e['source'][field]=fragment
            else:e[field]=fragment
            before=self.all_text()
            self.expect('sensitive_content_not_permitted',lambda:self.store.apply(e))
            self.assertEqual(before,self.all_text());self.assertNotIn(fragment,self.all_text())

    def refused(self, text, field):
        """Whether the store refuses this text in this field (and writes nothing)."""
        e = self.event(source_id='event-' + str(abs(hash((text, field)))))
        if field == 'original':
            e['source']['original'] = 'I prefer blue. ' + text
        elif field == 'location':
            e['source']['location'] = text
        elif field == 'value':
            e['value'], e['source']['original'] = text, text
        else:
            e[field] = text
        before = self.all_text()
        try:
            self.store.apply(e)
        except pk.KnowledgeError as exc:
            self.assertEqual(('sensitive_content_not_permitted', before), (str(exc), self.all_text()))
            return True
        return False

    def test_secrets_and_numbers_are_refused_in_every_written_form(self):
        # Number and key shapes are joined here, so that no such shape stands in this file.
        phone, card = '090' + '1234' + '5678', '1234' + '5678' + '9012' + '3456'
        wide = lambda t: ''.join(chr(ord(c) + 0xfee0) if '!' <= c <= '~' else c for c in t)
        texts = [
            'passwordはabc123', 'secretはabc', 'addressは東京', 'accountはabc', 'これはpasswordです', 'my_password', 'password1',
            'メモ\npassword\nabc', 'メモ\nsecret\nabc', 'メモ\taddress\t東京',                  # line breaks and tabs beside a word
            wide('password') + 'はabc', wide('secret') + ' abc', wide('PIN') + 'は1234',            # full width
            'パス ワードはabc', 'パ ス ワ ー ド', 'パス・ワード', 'パス\nワード', 'p a s s w o r d', 'pass-word', 'pass word is abc',
            'パス\u200bワード', 'pass\u200bword', 'ﾊﾟｽﾜｰﾄﾞはabc', 'ぱすわーどはabc', '住 所は東京', '口・座',
            'PINは1234', 'my PIN is 1234', 'pin: 1234', 'pinは1234', 'pin code', 'ピンコード', '暗証番号', 'passcodeはabc', 'passcode abc', 'パスコード',
            'passphrase', 'パスフレーズ', 'APIキーはabc', 'API キー', 'api_key=abc', 'api key abc', 'apikey', wide('API') + 'キー', 'アクセスキー',
            'トークンはabc', 'tokenはabc', 'access token abc', 'access tokens', 'シークレットはabc', '認証コードはabc', 'カード番号', '電話番号',
            card, 'カードは' + card + 'です', '-'.join(re.findall('....', card)), ' '.join(re.findall('....', card)),
            '\u3000'.join(re.findall('....', wide(card))), ' '.join(card), '3782' + '822463' + '10005', '3782-' + '822463-' + '10005',
            phone, '電話は' + phone + 'です', wide(phone), '090-' + '1234-' + '5678', '090 ' + '1234 ' + '5678', '090\u2212' + '1234\u2212' + '5678',
            '090.' + '1234.' + '5678', '03' + '1234' + '5678', '(03)' + '1234-' + '5678', '03-' + '1234-' + '5678', ' '.join(phone),
            '+81 ' + '90-1234-' + '5678', '+81' + '90' + '1234' + '5678', '2件目 3 090-' + '1234-' + '5678', '〒100-' + '0001東京',
            'a' + '@' + 'example.com', '連絡はa' + '@' + 'example.comまで', wide('a' + '@' + 'example.com'), 'a ' + '@ ' + 'example.com',
            'sk-' + 'a1B2' * 6, 'gh' + 'p_' + 'a1B2' * 9, 'AK' + 'IA' + 'ABCD' * 4, 'xo' + 'xb-' + '1234567890-abc', '値はsk-' + 'a1B2' * 6 + 'です',
            'BEGIN RSA ' + 'PRIVATE KEY',
            'pin 1234', 'ピンは1234', 'ピン番号1234', 'ピン番号は 1234', 'ぴんは1234', 'PWはhoge1234', 'pw: hoge', 'PW hoge1234', '認証番号は123456',
            '確認番号は123456', '確認番号 AB12CD', 'OTPは123456', 'one-time code 123456', 'ワンタイムコード', 'ワンタイムパスはabc', '合言葉はひまわり', '合い言葉', 'あいことばはひまわり',
            'credentials', 'awsCredentials', 'クレデンシャル', 'clientsecret', 'clientSecret=abc', 'secretkey', 'あんしょう番号', 'あんしょうばんごうは', 'アンショウ番号',
            'じゅうしょください', 'OTPという番号は123456', 'ピンは1234 本人だけ', 'じゅうしょは東京', 'ジュウショは東京', 'メアドはこれ', '〒' + '1000001', '〒 100 ' + '0001', '郵便番号は' + '1000001', '100-' + '0001' + '分', '123-' + '4567',
            '、'.join(re.findall('....', card)), ', '.join(re.findall('....', card)), wide(','.join(re.findall('....', card))), '，'.join(re.findall('....', card)),
            '4000 ' + '0000 ' + '0000 ' + '0002', '4000 ' + '1000 ' + '2000 ' + '3000', '3782,' + '822463,' + '10005', '090、' + '1234、' + '5678', '03-' + '1030-' + '1130']
        passed = [t for t in texts if not self.refused(t, 'original')]
        self.assertEqual([], passed)
        for field in ('value', 'interpretation', 'location'):
            self.assertEqual([], [t for t in texts if not self.refused(t, field)], field)

    def test_ordinary_sentences_are_kept(self):
        texts = [
            '打ち合わせは午前がいい', '資料は結論から書いてほしい', '1月は週2件までにしたい', '来週は2026-01-05から2026-01-09まで休む',
            '2026-01-05 10:30-11:30 の打ち合わせ', '2026-01-03 1030-1130 は集中する時間', '20260105-20260110 は出張', '2026/01/05 09:00 の会話',
            '予算の目安は 120,000 と 98,000', '2024 2025 2026 2027 の4年分', '版は 1.12.0 と 2.9.0', '議事録は 1200 字まで', '10 20 30 40 50 の順',
            '1 2 3 4 5 6 7 8 9 10 11 12 の順', 'コンパスとワードを使う', 'コンパス、ワード、表計算を使う', 'compass word game', 'encompass words', 'バイパスは通らない',
            'pin the note to the board', 'pinned post を先に読む', 'スピンコートの話', '投稿をピン留めする', 'ping を打つ', 'PINGの結果を見る', 'the spinning top',
            'トークンの使用量を減らしたい', 'トークン数の少ない書き方がいい', 'fewer tokens per answer', 'token usage は小さく', 'ネットワークの図が好き',
            'addressed the review comments', 'accounting の本が好き', 'childhood の話', 'secretary に任せる', 'キーボードは静かなものがいい', '鍵盤の練習を続ける',
            'アクセスしやすい場所がいい', 'APIの説明は図がいい', '国の計画を読む', '静かな場所、朝の時間がいい', '電話より文章がいい', 'カードゲームが好き',
            'talk-20260105' + '103000-1', 'msg-20260105' + '103000123', 'https://example.com/post/187' + '0' * 16, 'ts 1736050000' + '.123456',
            '3f2b8c1e-' + '0123-4567-8901-' + '234567890123', '0123456789abcdef' * 4, '時差は +09:00', '@ をつけて呼んでほしい',
            '1200-1300 1400-1500 が空き', 'シフト 0800-1200 1300-1700', '0900-1000、1100-1200、1300-1400 が会議', '0900-1000、150人の説明会',
            '候補は 1200、1300、1400、1500', '予算は100-2000円', '100-2000円くらい', '100-2000ドルまで', '300-1500件の間', '参加は 100-1200人', '¥100-2000 の菓子', '長さは 400-1200字以内', '120-1500人が参加',
            '1000, 2000, 3000, 4000 の4段階', '1500、2500、3500、4500 の順', '見積もりは 1,000,000、2,000,000、3,000,000', '合計 1,234,567,890', '120,000,000 と 98,000,000',
            '2024、2025、2026、2027', 'ピン 3 本で留める', 'ピンは3本使う', 'ピンは1200本使う', 'スピン1200回転', 'pin 3 notes', 'PWAの画面を作る', '予約の確認番号を控える', '番号の確認は後で',
            'じゅうしょくを断る', 'ピンは2026年に買った', '言い合い言葉が過ぎた', 'OTPという略語', 'OTPとは何か',
            'じゅうしょうではない', 'ワンタイムの依頼', '〒マークの使い方', '言葉を合わせる']
        for field in ('original', 'interpretation', 'location'):
            self.assertEqual([], [t for t in texts if pk.sensitive_content({field: t})], field)
        for n, text in enumerate(texts):
            e = self.event(key='synthetic.k' + str(n), source_id='ok-' + str(n), value=text)
            e['source']['original'] = text
            self.assertEqual('accepted', self.store.apply(e)['status'], text)
        self.assertEqual(len(texts), len(self.store.select()['records']))   # and the store still opens

    def test_the_exceptions_of_otp_and_the_address_word_are_narrow(self):
        """OTP is let through only as a word being talked about, and the kana of an address only as another word."""
        values = ('abcdef', 'ひまわり', '七三九二〇一', '739201', '「ひまわり」', 'ABCD')
        texts = [head + tail + v for v in values for head in ('OTP', 'otp', 'ＯＴＰ', 'OTP ', '「OTP」', 'O T P')
                 for tail in ('という番号は', 'という番号', 'というのは', 'という略語は', 'という言葉は', 'という言葉が', 'という言葉、', 'という言葉。', 'という言葉 ', 'という仕組みは',
                              'という仕組みの', 'という略語を知った。', 'という略語を知った ', 'という略語を知った。値は', 'トイウ番号ハ', 'とは', 'とは ', 'とは何か。', 'とは何か ', 'って何？', 'って何、', 'って', 'は', ' は ')]
        texts += ['OTPという言葉をひまわりにした', 'OTPという言葉を使ってひまわり', 'OTPという言葉を知ったひまわり', '739201がOTPという略語', '739201 OTPとは何か', 'OTPとは' + '1234', 'OTPという値を控えた']
        places = ('くまもとし', 'くらしきし', 'くにたちし', 'くにさきし', 'くのへむら', 'くがやま', 'くもじ', 'くはら', 'くだん', 'くだまつし', 'くやま', 'くさつし', 'くしろし', 'くれし', 'くわなし',
                  'くるめし', 'くき', 'くまもとし1-2-3', 'とうきょう', 'うえの', 'うつのみやし', 'うらわ', 'うじし', 'うべし', 'うわじまし', 'うとし', 'うだし', 'うなづき', 'うきょうく')
        kata = str.maketrans({c: c + 0x60 for c in range(0x3041, 0x3097)})
        for word in ('じゅうしょ', 'ジュウショ'):
            texts += [head + word + p for head in ('', '私の', 'メモ: ') for p in places] + [word + p.translate(kata) for p in places]
        texts += ['じゅうしょ くまもとし', 'じゅうしょ・くまもとし', 'じゅう しょ くまもと', 'じゅうしょく くまもとし', 'じゅうしょください', 'じゅうしょくれる', 'じゅうしょくの町1-2-3',
                  'じゅうしょくは熊本市', 'じゅうしょくの1-2-3', 'じゅうしょく3丁目']
        # the value given beside the word, in a sentence that is about the word only on its face
        texts += [head + tail for head in ('OTP', 'otp', '「OTP」', 'オーティーピー(OTP)') for tail in (
            'という言葉を使ってひまわりにした', 'という言葉を使ってひまわりとした', 'という言葉を使いひまわりにする', 'という言葉を聞いてひまわりと覚えた', 'という略語を知ってひまわりに決めた',
            'という言葉を覚えてひまわりを使う', 'という言葉についてひまわりと覚えた', 'という言葉についてひまわりを使う', 'という言葉の意味をひまわりにした', 'という言葉の話でひまわりと書く',
            'という言葉が難しくてひまわりにした', 'という言葉がありひまわりという')]
        texts += [value + gap + tail for value in ('七三九二〇一', '七三九二', '7 3 9 2 0 1', '739 201', '73 92 01', '七 三 九 二', 'ななさんきゅうにぜろいち', 'なな さん きゅう に', 'ナナサンキュウニ')
                  for gap in ('が', ' ', 'は', '、', 'を') for tail in ('OTPという略語', 'OTPとは何か', 'OTPという言葉を知った')]
        # places that start with うと, うだ and the like, told by the letter of a place or a number near them
        for word in ('じゅうしょ', 'ジュウショ'):
            texts += [word + p for p in ('うと市', 'うだ市', 'うと市本町', 'うだ郡', 'うとの町1-2', 'うど町', 'うから町', 'うの市', 'うはら区', 'うを3丁目', 'うに12番', 'う 中央区', 'うだ 2番地')]
        for field in ('original', 'interpretation', 'location'):
            self.assertEqual([], [t for t in texts if not pk.sensitive_content({field: t})], field)
        kept = ['OTPという略語', 'OTPという略語を知った', 'OTPという略語を知った。', 'OTPという略語を教わった', 'OTPという仕組みを使いたくない', '「OTP」という略語を知った', 'OTPという言葉の意味', 'OTPという言葉が分からない', 'OTPという仕組みを学びたい', 'OTPという仕組みについて',
                'OTPという言葉です', 'OTPとは何か', 'OTPとは', 'OTPって何', 'OTPって何ですか？', 'otpという用語を調べる',
                'じゅうしょく', 'じゅうしょくの話', 'じゅうしょくのはなし', 'じゅうしょくを断る', 'じゅうしょくをことわる', 'じゅうしょくは静かな人', 'じゅうしょくに会う', 'じゅうしょくさんの話', 'じゅうしょくです', 'ジュウショクの話',
                'じゅうしょう', 'じゅうしょうではない', '重症ではない', 'じゅうしょうだった', 'じゅうしょうしゃは2人', 'じゅうしょうの人', 'じゅうしょうとしてあつかう', 'じゅうしょうかを防ぐ', 'じゅうしょう者', 'ジュウショウではない', 'ジュウショウデハナイ']
        kept += ['OTPという言葉を使ってみた', 'OTPという言葉を使っている', 'OTPという略語を知っている', 'OTPという略語を覚えておきたい', 'OTPという仕組みを説明してほしい', 'OTPという言葉について調べた', 'OTPという仕組みについて知りたい',
                 'OTPという言葉の意味を知りたい', 'OTPという言葉の意味が分からない', 'OTPという用語を説明する', 'OTPという言葉があった', 'OTPという仕組みが難しい', 'OTPという言葉を教えてもらった',
                 '2026年にOTPという略語を知った', '3回目のOTPという言葉', '一番にOTPという略語を知った', '会議でOTPという略語を知った', '2026-01-05 OTPという略語を知った']
        self.assertEqual([], [t for t in kept if pk.sensitive_content({'original': t})])

    def test_a_value_given_before_otp_digit_by_digit_or_in_groups_is_refused(self):
        tails = ('OTPという略語', 'OTPとは何か', 'OTPという言葉を知った', '「OTP」という略語を知った', 'ＯＴＰという略語', 'O T Pという略語')
        values = ['、'.join(v) for v in (('いち', 'に', 'さん', 'し'), ('し', 'く', 'まる', 'いち'), ('なな', 'さん', 'く', 'に', 'まる', 'いち'), ('よん', 'し', 'ご', 'く'), ('まる', 'まる', 'に', 'し', 'ご', 'ろく'),
                                          ('にー', 'さん', 'しー', 'ごー'), ('いち', '2', 'さん', '四'))]
        kata = str.maketrans({c: c + 0x60 for c in range(0x3041, 0x3097)})
        values += [v.replace('、', sep) for v in values[:3] for sep in (' ', '・', ',', '。', '-', '、 ', '/', '\u30fc')] + [v.translate(kata) for v in values]
        values += ['いちにさんしごろく', 'まるいちくよんしに']
        values += ['739-201', '73-92-01', '7392-01', '73-92', '739 - 201', '739\u2010201', '739\u2212201', '739\u30fc201', '1234-5678', '99-42-30', '739\uff0d201', '10-2030', '739-201-55']
        texts = [value + gap + tail for value in values for gap in ('が', ' ', 'は', '、', 'を') for tail in tails]
        self.assertEqual([], [t for t in texts if not pk.sensitive_content({'original': t})])
        kept = [head + tail for tail in ('OTPという略語を知った', ' OTP という略語を知った', 'OTPとは何か') for head in (
            '2026-12-30 に', '2026-12-30に', '2026\u201012\u201030に', '2026-1-5に', '2026-12-30、', '12-30 に', '1-15の会議で', '2026-12の会議で', '26-12-30に', '10-12時に', '10-20人に',
            '12/28-12/30に', '2026/12/30に', '3-10ページの', '第2-1章の', 'しごとに', 'にちように', 'くわしく', 'まるで', 'さんごくしに', 'いちにちに', 'すし、くし、にくと', 'あさ、ひるに', 'かいぎで、')]
        kept.append('OTPという略語を知った')
        self.assertEqual([], [t for t in kept if pk.sensitive_content({'original': t})])

    def test_a_postal_code_is_refused_whatever_follows_it(self):
        """A place, a building or a department can start with the letter of a unit."""
        names = ('名古屋市中区', '名張市', '本町', '本郷', '本社', '本店あて', '本・支店', '台東区', '台場', '台の原', '台ノ下', '台が原', '分室あて', '分館', '日本橋',
                 '日野市', '日の出町', '日ノ出町', '人形町', '人事部', '人吉市', '万代', '万世橋', '千代田区', '億の家', '件名の係', '字東', '文字の係', '語学の係',
                 '個人宅', '枚方市', '冊子の係', '回答の係', '行田市', '行政の係', '秒の係', '時間外の窓口', '歩行町', '度会郡', '円山町', '年金の係', 'ドルの係', 'ページの係')
        codes = [a + '-' + b for a, b in (('460', '8501'), ('110', '8615'), ('100', '2000'), ('060', '1200'), ('150', '0002'))]
        texts = [head + code + gap + name for head in ('', '届け先は ', '1. ', '3,') for code in codes
                 for gap in ('', ' ', '\u3000', '\n', '、', '（', '/') for name in names]
        texts += [code + ' ' + unit for code in codes for unit in ('円', '名', '人', '本', '件')]   # a space before the unit: not surely an amount
        texts += ['060-' + '1200円', '100-' + '0200円', '¥100-' + '0001', '1,100-' + '0001', '3,' + '460-' + '8501 名古屋']
        self.assertEqual([], [t for t in texts if not pk.sensitive_content({'original': t})])

    def test_a_telephone_number_is_refused_whatever_stands_before_it(self):
        """The number of a list item, a date, an amount; and groups that could also be read as times of day."""
        phones = [sep.join(groups) for sep in ('-', ' ', '.', '・') for groups in (
            ('03', '1111', '2222'), ('03', '1234', '1200'), ('04', '1030', '1130'), ('06', '0900', '1000'), ('090', '1200', '1300'),
            ('045', '123', '1200'), ('0120', '100', '200'), ('0900', '1000', '150'))]
        heads = ('', '1. ', '2 ', '(3) ', '1/', '1、', '1, ', '3,', '1,100、', '12・', '2026年 ', '2026、', '2026, ', '2026,', '内線3,')
        texts = [head + phone + tail for head in heads for phone in phones for tail in ('', ' にかける', '件', '人')]
        self.assertEqual([], [t for t in texts if not pk.sensitive_content({'original': t})])

    def test_an_identifier_can_hold_a_secret_too(self):
        phone = '090' + '1234' + '5678'
        for key, source_id in (('note.api_key', 'e1'), ('note.home_address', 'e1'), ('note.x', 'tel-' + phone), ('tel.' + phone, 'e1')):
            self.expect('sensitive_content_not_permitted', lambda: self.store.apply(self.event(key=key, source_id=source_id)))

    def test_allowed_sensitive_interpretation_stays_candidate(self):
        e=self.event(interpretation='password synthetic-restricted-interpretation')
        s=pk.Store(replace(self.policy,permitted_sensitive_keys=('synthetic.preference',)),self.caller,clock=lambda:NOW)
        self.assertEqual('candidate',s.apply(e)['status']);self.assertEqual([],s.select()['records'])
        self.assertEqual([],self.store.select()['records'])   # and without that permission it is a candidate that is never handed over

    def test_readback_withholds_tampered_sensitive_adopted_content(self):
        rid=self.store.apply(self.event())['id'];p=self.root/'accepted.md'
        body=p.read_text().replace('synthetic color preference','password synthetic-tampered-interpretation')
        p.write_text(body)
        out=self.store.select()
        self.assertEqual(([],[rid]),(out['records'],out['withheld']))
        self.assertNotIn('synthetic-tampered',json.dumps(out))

    # What a later version finds in a record an earlier version accepted: the word list grew after the save.
    def test_a_word_listed_later_withholds_only_that_record(self):
        rid=self.store.apply(self.event('目次 ひみつ12','e1',key='note.toc'))['id']
        self.store.apply(self.event('blue','e2',key='note.color'))
        self.assertEqual([],self.store.select()['withheld'])
        with later_words('目次'):
            out=self.store.select()
            self.assertEqual((['blue'],[rid]),([r['value'] for r in out['records']],out['withheld']))
            self.assertNotIn('目次',json.dumps(out,ensure_ascii=False));self.assertNotIn('note.toc',json.dumps(out))
            self.expect('sensitive_content_not_permitted',lambda:self.store.apply(self.event('目次','e3',key='note.other')))
            self.assertEqual('accepted',self.store.apply(self.event('mornings','e4',key='note.time'))['status'])   # another save
            self.assertEqual(2,self.store.apply(self.event('red','e5',key='note.color',action='change',replaces_version=1))['version'])
            self.assertIn('ひみつ12',self.all_text())   # kept as it is until the owner says so
            self.expect('target_not_found',lambda:self.store.apply({'action':'forget','record_id':'0'*32,'instruction_source_id':'f0'}))
            for bad in ({'action':'withdraw','record_id':rid},{'action':'forget','record_id':rid,'key':'note.toc'}):
                self.expect('event_fields_mismatch',lambda:self.store.apply({**bad,'instruction_source_id':'f0'}))
            out=self.store.apply({'action':'forget','record_id':rid,'instruction_source_id':'f1'})
            self.assertEqual(('forget',1,rid),(out['status'],out['affected_count'],out['id']));self.assertNotIn('key',out)
            self.assertNotIn('ひみつ12',self.all_text())
            out=self.store.select()
            self.assertEqual((['mornings','red'],[]),(sorted(r['value'] for r in out['records']),out['withheld']))
            ok=next(r['id'] for r in out['records'])   # an ID stands in for the key of a withheld record only
            self.expect('target_not_found',lambda:self.store.apply({'action':'forget','record_id':ok,'instruction_source_id':'f2'}))

    def test_a_withheld_record_can_be_forgotten_by_its_key_and_old_versions_too(self):
        self.store.apply(self.event('目次','e1'));self.store.apply(self.event('red','e2',action='change',replaces_version=1))
        with later_words('目次'):
            self.assertEqual((['red'],[]),([r['value'] for r in self.store.select()['records']],self.store.select()['withheld']))
            managed=pk.Store(replace(self.policy,actions=('manage',)),self.caller,clock=lambda:NOW).manage()
            self.assertEqual((1,1,0),(len(managed['records']),len(managed['withheld']),managed['unreadable_count']))
            self.assertNotIn('目次',json.dumps(managed,ensure_ascii=False))
            self.assertEqual(2,self.store.apply({'action':'forget','key':'synthetic.preference','instruction_source_id':'f1'})['affected_count'])
        self.assertNotIn('目次',self.all_text())

    def test_a_forget_by_id_leaves_the_version_in_use(self):
        old=self.store.apply(self.event('目次 ひみつ12','e1'))['id'];self.store.apply(self.event('red','e2',action='change',replaces_version=1))
        self.store.apply(self.event('green','e3'))   # a candidate of the same key
        with later_words('目次'):
            out=self.store.apply({'action':'forget','record_id':old,'instruction_source_id':'f1'})
            self.assertEqual((1,2,old),(out['affected_count'],out['kept_count'],out['id']));self.assertNotIn('key',out)
            self.assertNotIn('ひみつ12',self.all_text());self.assertIn('green',self.all_text())
            self.assertEqual((['red'],[]),([r['value'] for r in self.store.select()['records']],self.store.select()['withheld']))
            self.assertEqual(3+1,self.store.apply(self.event('blue','e4',action='change',replaces_version=2))['version'])   # the key is open
            self.expect('target_not_found',lambda:self.store.apply({'action':'forget','record_id':old,'instruction_source_id':'f2'}))

    def test_a_forget_by_id_closes_the_key_when_every_version_is_withheld(self):
        self.store.apply(self.event('目次 一','e1'));rid=self.store.apply(self.event('目次 二','e2',action='change',replaces_version=1))['id']
        with later_words('目次'):
            out=self.store.apply({'action':'forget','record_id':rid,'instruction_source_id':'f1'})
            self.assertEqual((2,0),(out['affected_count'],out['kept_count']));self.assertNotIn('目次',self.all_text())
            self.expect('withdrawn_key_requires_new_owner_decision',lambda:self.store.apply(self.event('blue','e3')))

    def test_a_cut_off_write_can_be_finished_after_the_word_list_grew(self):
        actual=self.store._atomic
        def crash(fd,name,body):
            if name=='candidates.md':raise OSError('simulated-crash')
            actual(fd,name,body)
        with patch.object(self.store,'_atomic',side_effect=crash):
            with self.assertRaises(OSError):self.store.apply(self.event('目次'))
        with later_words('目次'):
            self.assertEqual('recovered_forward',self.store.recover()['status'])
            self.assertEqual(([],1),(self.store.select()['records'],len(self.store.select()['withheld'])))

    def test_approval_words_with_a_value_after_a_short_word(self):
        for text in ('pinは1234','pin 1234','ピンは1234','OTPは123456','合言葉はhima1234','認証番号は123456','PWはhoge1234','確認番号は123456'):
            self.assertTrue(pk.holds_secret_value(text),text)
        for text in ('合言葉は残さない','PWは保存しないで','認証番号は入れない','期限は 180 日で'):
            self.assertFalse(pk.holds_secret_value(text),text)

    def test_fifo_store_lock_and_journal_reject_without_blocking(self):
        # Test each descriptor through a subprocess deadline so a regression
        # cannot freeze this suite. No writer is present on any synthetic FIFO.
        request={'action':'select','policy':self.policy.__dict__,'caller':self.caller.__dict__}
        cli=[sys.executable,'-B',str(Path(pk.__file__).resolve())]
        for name in ['accepted.md','candidates.md',pk.LOCK,pk.JOURNAL]:
            path=self.root/name;backup=None
            if path.exists():backup=path.read_bytes();path.unlink()
            os.mkfifo(path,0o600)
            try:
                result=subprocess.run(cli,input=json.dumps(request),text=True,capture_output=True,timeout=2)
                self.assertEqual(2,result.returncode)
                self.assertEqual('file_owner_permissions_or_link',json.loads(result.stdout)['error'])
                self.assertEqual('',result.stderr)
            finally:
                path.unlink()
                if backup is not None:path.write_bytes(backup);path.chmod(0o600)

    def test_original_and_interpretation_remain_separate(self):
        result = self.store.apply(self.event())
        selected = self.store.select()["records"]
        self.assertEqual(1, len(selected)); self.assertEqual(1, result["version"])
        self.assertEqual("I prefer blue", selected[0]["source"]["original"])
        self.assertEqual("synthetic color preference", selected[0]["interpretation"])
        self.assertEqual("policy", selected[0]["period_origin"])

    def test_permissions_are_private(self):
        self.assertEqual(0o700, stat.S_IMODE(self.root.stat().st_mode))
        for p in self.root.iterdir():
            self.assertEqual(0o600, stat.S_IMODE(p.stat().st_mode))

    def test_same_event_is_idempotent(self):
        first = self.store.apply(self.event());before=self.all_text()
        again = self.store.apply(self.event())
        self.assertEqual("duplicate", again["status"]); self.assertEqual(first["revision"], again["revision"])
        self.assertEqual(before, self.all_text())

    def test_repeated_fact_is_not_a_new_version_or_ttl_refresh(self):
        self.store.apply(self.event());record=self.store.select()["records"][0]
        later = pk.Store(self.policy, self.caller, clock=lambda: NOW+timedelta(days=1))
        self.assertEqual("duplicate", later.apply(self.event(source_id="event-2"))["status"])
        self.assertEqual(record, later.select()["records"][0])

    def test_source_id_content_reuse_is_conflict(self):
        self.store.apply(self.event())
        self.expect("source_event_conflict", lambda: self.store.apply(self.event("red")))

    def test_explicit_change_switches_current_version(self):
        self.store.apply(self.event())
        self.store.apply(self.event("red", "event-2", action="change", replaces_version=1))
        selected=self.store.select()["records"]
        self.assertEqual([("red",2)], [(v["value"],v["version"]) for v in selected])
        self.assertIn('"status":"superseded"',self.all_text())

    def test_ambiguous_different_fact_remains_candidate(self):
        self.store.apply(self.event())
        self.assertEqual("candidate", self.store.apply(self.event("red", "event-2"))["status"])
        self.assertEqual(["blue"], [v["value"] for v in self.store.select()["records"]])

    def test_inference_is_never_adopted(self):
        e=self.event();e['source']['nature']='inference'
        self.assertEqual('candidate',self.store.apply(e)['status'])
        self.assertEqual([],self.store.select()['records'])

    def test_repost_is_not_assent(self):
        e=self.event();e['source']['nature']='repost'
        self.store.apply(e);self.assertEqual([],self.store.select()['records'])

    def test_interpretation_not_in_original_stays_candidate(self):
        e=self.event();e['value']='not literally present'
        self.assertEqual('candidate',self.store.apply(e)['status'])
        self.assertEqual([],self.store.select()['records'])

    def test_unknown_validity_never_becomes_forever(self):
        s=pk.Store(replace(self.policy,default_ttl_days=None),self.caller,clock=lambda:NOW)
        s.apply(self.event());self.assertEqual([],s.select()['records'])
        self.assertIn('"period_origin":"unknown"',self.all_text())

    def test_stated_period_is_kept_distinct_from_policy(self):
        e=self.event(valid_from=(NOW-timedelta(hours=1)).isoformat(),valid_until=(NOW+timedelta(hours=1)).isoformat())
        self.store.apply(e);self.assertEqual('statement',self.store.select()['records'][0]['period_origin'])

    def test_expired_and_future_records_excluded(self):
        for begin,end in [(NOW-timedelta(days=2),NOW-timedelta(days=1)),(NOW+timedelta(days=1),NOW+timedelta(days=2))]:
            e=self.event(key='synthetic.'+str(abs(int(begin.timestamp()))),source_id='event.'+str(abs(int(begin.timestamp()))),
                         valid_from=begin.isoformat(),valid_until=end.isoformat())
            self.store.apply(e)
        self.assertEqual([],self.store.select()['records'])

    def test_wrong_purpose_fails_before_reading(self):
        s=pk.Store(self.policy,replace(self.caller,purpose='different'),clock=lambda:NOW)
        with patch.object(s,'_directory',side_effect=AssertionError('must not touch root')):
            self.expect('purpose_mismatch',s.select)

    def test_record_for_other_purpose_is_not_selected(self):
        self.store.apply(self.event())
        p=replace(self.policy,purpose='another');c=replace(self.caller,purpose='another')
        self.assertEqual([],pk.Store(p,c,clock=lambda:NOW).select()['records'])

    def test_company_shared_unknown_fail_before_any_files(self):
        for boundary in ['company','shared','unknown']:
            s=pk.Store(self.policy,replace(self.caller,boundary=boundary),clock=lambda:NOW)
            with patch.object(s,'_directory',side_effect=AssertionError('must not touch root')):
                self.expect('private_caller_required',s.select)

    def test_wrong_owner(self):
        s=pk.Store(self.policy,replace(self.caller,owner_id='someone-else'),clock=lambda:NOW)
        self.expect('owner_mismatch',s.select)

    def test_processing_destination_mismatch(self):
        s=pk.Store(self.policy,replace(self.caller,processing_destination='other-ai'),clock=lambda:NOW)
        self.expect('processing_destination_mismatch',s.select)

    def test_expired_permission_and_forbidden_action(self):
        s=pk.Store(replace(self.policy,expires_at=NOW.isoformat()),self.caller,clock=lambda:NOW)
        self.expect('permission_expired_or_not_started',s.select)
        s=pk.Store(replace(self.policy,actions=('select',)),self.caller,clock=lambda:NOW)
        self.expect('action_not_permitted',lambda:s.apply(self.event()))

    def test_sensitive_and_third_party_not_copied_to_candidates(self):
        for mode in ['sensitive','third_party']:
            e=self.event('fabricated-private-fragment',risk=mode)
            before=self.all_text();self.expect('sensitive_content_not_permitted',lambda:self.store.apply(e))
            self.assertEqual(before,self.all_text())
        e=self.event();e['source']['subject']='other'
        self.expect('sensitive_content_not_permitted',lambda:self.store.apply(e))

    def test_misclassified_sensitive_original_is_denied(self):
        e=self.event('fabricated-password');e['source']['original']='password is fabricated-password'
        self.expect('sensitive_content_not_permitted',lambda:self.store.apply(e))
        self.assertNotIn('fabricated-password',self.all_text())

    def test_sensitive_specific_permission_does_not_confirm_it(self):
        p=replace(self.policy,permitted_sensitive_keys=('synthetic.preference',))
        e=self.event('synthetic-restricted',risk='sensitive')
        s=pk.Store(p,self.caller,clock=lambda:NOW)
        self.assertEqual('candidate',s.apply(e)['status']);self.assertEqual([],s.select()['records'])

    def test_schema_invalid_input_is_rejected_without_mutation(self):
        for overrides in [{'kind':'anything'},{'purposes':['unknown']},{'risk':None}]:
            before=self.all_text()
            with self.assertRaises(pk.KnowledgeError):self.store.apply(self.event(**overrides))
            self.assertEqual(before,self.all_text())

    def test_stale_revision_and_stale_version_conflict(self):
        self.store.apply(self.event())
        self.expect('revision_conflict',lambda:self.store.apply(self.event('red','event-2'),expected_revision=0))
        self.expect('version_conflict',lambda:self.store.apply(self.event('red','event-2',action='change',replaces_version=99)))

    def test_correction_requires_confirmed_original(self):
        self.store.apply(self.event());e=self.event('red','event-2',action='correct',replaces_version=1)
        e['source']['nature']='uncertain'
        self.expect('confirmed_change_required',lambda:self.store.apply(e))

    def test_correction_and_forget_remove_all_versions_and_candidates(self):
        self.store.apply(self.event('synthetic-blue'))
        self.store.apply(self.event('synthetic-maybe','event-2'))
        self.store.apply(self.event('synthetic-red','event-3',action='correct',replaces_version=1))
        self.assertEqual(['synthetic-red'],[v['value'] for v in self.store.select()['records']])
        result=self.store.apply({'action':'forget','key':'synthetic.preference','instruction_source_id':'forget-1'})
        self.assertEqual(3,result['affected_count']);self.assertEqual([],self.store.select()['records'])
        for fragment in ['synthetic-blue','synthetic-maybe','synthetic-red','synthetic color preference','event-1','event-2','event-3']:
            self.assertNotIn(fragment,self.all_text())
        self.assertFalse((self.root/pk.JOURNAL).exists())
        self.expect('withdrawn_key_requires_new_owner_decision',lambda:self.store.apply(self.event()))

    def test_withdraw_blocks_reference(self):
        self.store.apply(self.event());self.store.apply({'action':'withdraw','key':'synthetic.preference','instruction_source_id':'withdraw-1'})
        self.assertEqual([],self.store.select()['records']);self.assertIn('"status":"withdrawn"',self.all_text())

    def test_ambiguous_delete_not_wildcard(self):
        self.store.apply(self.event());before=self.all_text()
        self.expect('invalid_key',lambda:self.store.apply({'action':'forget','key':'*','instruction_source_id':'event-2'}))
        self.assertEqual(before,self.all_text())

    def test_permissions_and_hardlink_rejected(self):
        p=self.root/'accepted.md';p.chmod(0o644)
        self.expect('file_owner_permissions_or_link',self.store.select);p.chmod(0o600)
        os.link(p,self.root/'extra-link')
        self.expect('file_owner_permissions_or_link',self.store.select)

    def test_bad_root_owner_and_mode_rejected(self):
        self.root.chmod(0o755)
        self.expect('root_owner_or_permissions',self.store.select);self.root.chmod(0o700)
        with patch('personal_knowledge.os.getuid',return_value=os.getuid()+1):
            self.expect('root_owner_or_permissions',self.store.select)

    def test_file_symlink_does_not_read_or_write_target(self):
        p=self.root/'accepted.md';p.rename(self.root/'outside');p.symlink_to(self.root/'outside')
        before=(self.root/'outside').read_bytes()
        self.expect('file_unavailable_or_link',lambda:self.store.apply(self.event()))
        self.assertEqual(before,(self.root/'outside').read_bytes())

    def test_root_or_parent_symlink_is_not_followed(self):
        parent=self.root.parent;link=parent/(self.root.name+'-link');link.symlink_to(self.root,target_is_directory=True)
        self.addCleanup(link.unlink)
        s=pk.Store(replace(self.policy,root=str(link)),self.caller,clock=lambda:NOW)
        self.expect('root_unavailable_or_link',s.select)

    def test_writer_lock_contention_is_immediate_and_no_mutation(self):
        with (self.root/pk.LOCK).open('rb') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);before=self.all_text()
            self.expect('writer_busy',lambda:self.store.apply(self.event()));self.assertEqual(before,self.all_text())

    def test_crash_between_two_file_replaces_recovers_forward(self):
        actual=self.store._atomic
        def crash(fd,name,body):
            if name=='candidates.md':raise OSError('simulated-crash')
            actual(fd,name,body)
        with patch.object(self.store,'_atomic',side_effect=crash):
            with self.assertRaises(OSError):self.store.apply(self.event())
        self.expect('recovery_required',self.store.select)
        self.assertEqual('recovered_forward',self.store.recover()['status'])
        self.assertEqual(['blue'],[v['value'] for v in self.store.select()['records']])

    def test_crash_during_forget_never_journals_or_restores_deleted_value(self):
        self.store.apply(self.event('synthetic-forgotten-value'));actual=self.store._atomic
        def crash(fd,name,body):
            if name=='candidates.md':raise OSError('simulated-crash')
            actual(fd,name,body)
        with patch.object(self.store,'_atomic',side_effect=crash):
            with self.assertRaises(OSError):self.store.apply({'action':'forget','key':'synthetic.preference','instruction_source_id':'forget-1'})
        self.assertNotIn('synthetic-forgotten-value',(self.root/pk.JOURNAL).read_text())
        self.store.recover();self.assertNotIn('synthetic-forgotten-value',self.all_text())
        self.assertEqual([],self.store.select()['records'])

    def test_recovery_conflict_preserves_unknown_writer_changes(self):
        actual=self.store._atomic
        def crash(fd,name,body):
            if name=='candidates.md':raise OSError('simulated-crash')
            actual(fd,name,body)
        with patch.object(self.store,'_atomic',side_effect=crash):
            with self.assertRaises(OSError):self.store.apply(self.event())
        p=self.root/'candidates.md';p.write_text('unexpected writer body');before=p.read_text()
        self.expect('recovery_conflict',self.store.recover);self.assertEqual(before,p.read_text())

    def test_recovery_needs_its_own_permission(self):
        p=replace(self.policy,actions=('select',));s=pk.Store(p,self.caller,clock=lambda:NOW)
        self.expect('action_not_permitted',s.recover)

    def test_unexpected_existing_files_are_never_overwritten(self):
        before=self.all_text();self.expect('unexpected_existing_files',self.store.initialize)
        self.assertEqual(before,self.all_text())

    def test_a_store_in_a_git_working_tree_is_refused_by_the_store_itself(self):
        inside = self.root / 'repo' / 'store'
        inside.mkdir(parents=True, mode=0o700)
        (self.root / 'repo' / '.git').mkdir()
        s = pk.Store(replace(self.policy, root=str(inside)), self.caller, clock=lambda: NOW)
        self.expect('store_inside_repository', s.initialize)
        self.assertEqual([], list(inside.iterdir()))
        (self.root / '.git').mkdir()   # and a store that ends up in one later is no longer read
        self.expect('store_inside_repository', self.store.select)

    def test_cli_default_does_not_print_private_values_or_error_inputs(self):
        realnow=datetime.now(timezone.utc)
        p=replace(self.policy,valid_from=(realnow-timedelta(days=1)).isoformat(),expires_at=(realnow+timedelta(days=1)).isoformat())
        self.store.apply(self.event('synthetic-color-secretless',
            valid_from=(realnow-timedelta(days=1)).isoformat(),valid_until=(realnow+timedelta(days=1)).isoformat()))
        request={'action':'select','policy':p.__dict__,'caller':self.caller.__dict__}
        cli=[sys.executable,'-B',str(Path(pk.__file__).resolve())]
        result=subprocess.run(cli,input=json.dumps(request),text=True,capture_output=True,check=True)
        self.assertTrue(json.loads(result.stdout)['ok']);self.assertNotIn('synthetic-color-secretless',result.stdout)
        private=subprocess.run(cli+['--private-output'],input=json.dumps(request),text=True,capture_output=True,check=True)
        self.assertIn('synthetic-color-secretless',private.stdout)
        request['caller']['boundary']='company'
        failed=subprocess.run(cli,input=json.dumps(request),text=True,capture_output=True)
        self.assertEqual(2,failed.returncode);self.assertNotIn('synthetic-color-secretless',failed.stdout+failed.stderr)


if __name__=='__main__':
    unittest.main(verbosity=2)
