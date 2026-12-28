#!/usr/bin/env python3
"""手元のLLMへのつなぎ方を、利用者の設定（.ai-plc/config.yaml の local_llm:）から読み、OpenWork 用の設定と起動ファイルの文を作る。

  今の設定を見る: python3 settings.py [--root <リポジトリ>]     （合言葉は読まず、置き場だけを出す。どこにも書かない）

設定の例（base_url と model だけが必須。書かなかった項目は下の値になる）:
  local_llm:
    base_url: https://llm.example.test:8089/v1   # OpenAI 互換の入口。同じ Mac なら http://127.0.0.1:11434/v1 など
    model: my-model                              # サーバーが知っているモデルの名前
    model_name: null            # 画面に出す名前。無ければ model
    provider_name: 手元のLLM    # 画面に出す提供元の名前
    api_key_file: null          # 合言葉（API キー）を書いたファイル。要らないサーバーなら null
    ca_file: null               # 自分で作った証明書を使うときの CA のファイル。要らなければ null
    allow_http: false           # ほかの機械へ暗号なし（http）でつなぐのを許すか
    context: 65536              # 一度に読める長さ（トークン）
    output: 8192                # 一度に書ける長さ（トークン）
    reasoning_effort: null      # 考える深さを選べるモデルだけ low / medium / high
    work_dir: ~/LocalLLM-normal # 普通の案件の作業フォルダ
終了コード: 0=できた（設定が無いときの案内を含む） / 1=設定の書き方が違う"""
import sys
sys.dont_write_bytecode = True
import argparse, ipaddress, json, os, re, shlex
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from check_case import yaml

CONFIG = Path(".ai-plc") / "config.yaml"
DEFAULTS = {"base_url": None, "model": None, "model_name": None, "provider_name": "手元のLLM", "api_key_file": None, "ca_file": None, "allow_http": False,
            "context": 65536, "output": 8192, "reasoning_effort": None, "work_dir": "~/LocalLLM-normal"}
GUIDE = """手元のLLMの設定がまだ無いので、何もしていない。
リポジトリの .ai-plc/config.yaml に、つなぎ先を書いてからもう一度動かす（ほかの項目は settings.py の説明にある）:
  local_llm:
    base_url: <OpenAI 互換の入口。例 http://127.0.0.1:11434/v1>
    model: <モデルの名前>"""
CLOSED = "http://127.0.0.1:9"  # 何も待っていない所。手元のLLMのほかへの通信をここへ向けて止める


class NotConfigured(Exception):
    pass


class Bad(Exception):
    pass


def find_root(start=None):
    """導入先（<repo>/.claude/skills/plc-local/Tools か .cursor）ならそのリポジトリ、そうでなければ今のフォルダ"""
    if start:
        return Path(start).expanduser().resolve()
    if HERE.parents[1].name == "skills" and HERE.parents[2].name in (".claude", ".cursor"):
        return HERE.parents[3]
    return Path.cwd().resolve()


def load(root=None):
    path = find_root(root) / CONFIG
    if not path.is_file():
        raise NotConfigured
    try:
        d = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        raise Bad(f"{CONFIG} を読めない")
    got = d.get("local_llm") if isinstance(d, dict) else None
    if got is None:
        raise NotConfigured
    return check(got)


def check(got):
    """書き方を確かめ、書かれていない項目を埋める。値は起動ファイルにも入るので、決めた形のほかは断る"""
    def need(ok, key, want):
        if not ok:
            raise Bad(f"local_llm.{key} は {want}")
    if not isinstance(got, dict):
        raise Bad("local_llm は「項目: 値」の形で書く")
    if odd := [str(k) for k in got if k not in DEFAULTS]:
        raise Bad(f"local_llm に知らない項目がある: {', '.join(odd)}")
    s = {**DEFAULTS, **got}
    if s["base_url"] is None or s["model"] is None:
        raise NotConfigured
    text = lambda v: isinstance(v, str) and v.strip() and not re.search(r"[\x00-\x1f{}]", v)
    need(text(s["base_url"]), "base_url", "http か https で始まる場所にする")
    try:
        u = urlsplit(s["base_url"])
        host, _ = u.hostname or "", u.port
    except ValueError:
        host, u = "", None
    need(u and u.scheme in ("http", "https") and re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?", host) and "@" not in u.netloc and not u.query and not u.fragment,
         "base_url", "http か https で始まる場所にする（合言葉は入れない。IPv6 の番号は使えない）")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    # 10進の1つの数・省略した形・0x の形も、つなぐときは番号として読まれる。どこを指すか見分けにくいので断る
    need((ip and str(ip) == host) or not re.fullmatch(r"\d+|0[xX][0-9A-Fa-f]*", host.rsplit(".", 1)[-1]), "base_url", "番号で書くなら、点で区切った4つの10進の数にする")
    need(not (ip and ip.is_global), "base_url", "自分の機械か、自分のネットワークの中の機械にする")
    here = host == "localhost" or bool(ip and ip.is_loopback)
    need(type(s["allow_http"]) is bool, "allow_http", "true か false にする")
    need(u.scheme == "https" or here or s["allow_http"], "base_url", "https にする（暗号なしでほかの機械へつなぐなら、allow_http: true も書く）")
    need(text(s["model"]), "model", "モデルの名前にする")
    for k in ("model_name", "api_key_file", "ca_file"):
        need(s[k] is None or text(s[k]), k, "文字か null にする")
    for k in ("provider_name", "work_dir"):
        need(text(s[k]), k, "文字にする")
    for k in ("context", "output"):
        need(type(s[k]) is int and s[k] > 0, k, "1以上の数にする")
    need(s["reasoning_effort"] in (None, "low", "medium", "high"), "reasoning_effort", "low・medium・high か null にする")
    for k in ("api_key_file", "ca_file", "work_dir"):
        if s[k]:
            s[k] = os.path.expanduser(s[k])
            need(os.path.isabs(s[k]), k, "~ か / で始まる場所にする")
    s["model_name"] = s["model_name"] or s["model"]
    s["host"] = host
    return s


def notice(s):
    """手元の機械と分からない名前なら、つなぎ先を知らせる文。分かるなら None（番号は check がインターネット上のものを断っている）"""
    host = s["host"].lower()
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        if "." not in host or host.endswith((".local", ".localhost", ".lan", ".internal", ".home.arpa")):
            return None
    return f"注意: このサーバーへ資料を送る: {s['base_url']}（名前だけでは、自分の機械かどうか分からない。外のサービスなら使わない）"


def opencode(s, key_file):
    """OpenWork（opencode）の設定。手元のLLMだけを使い、読む・探すは許可、書き込みは毎回確認、それ以外は禁止"""
    options = {"baseURL": s["base_url"], **({"apiKey": "{file:%s}" % key_file} if key_file else {})}
    model = {"name": f"{s['model_name']}（{s['provider_name']}）", "tool_call": True,
             **({"reasoning": True, "options": {"reasoningEffort": s["reasoning_effort"]}} if s["reasoning_effort"] else {}),
             "limit": {"context": s["context"], "output": s["output"]}}
    d = {"$schema": "https://opencode.ai/config.json", "enabled_providers": ["local-llm"], "model": f"local-llm/{s['model']}", "small_model": f"local-llm/{s['model']}",
         "share": "disabled", "autoupdate": False, "agent": {"title": {"disable": True}},  # 題名付けでLLMが塞がるのを防ぐ
         "provider": {"local-llm": {"npm": "@ai-sdk/openai-compatible", "name": s["provider_name"], "options": options, "models": {s["model"]: model}}},
         "permission": {"*": "deny", "read": "allow", "glob": "allow", "grep": "allow", "list": "allow", "edit": "ask", "external_directory": "deny"}}
    return json.dumps(d, ensure_ascii=False, indent=2) + "\n"


def hosts(s):
    return list(dict.fromkeys([s["host"], "127.0.0.1", "localhost"]))


def opener(s, app, ca, done, before="", private=False):
    """OpenWork を、手元のLLMだけに通信できる状態で開く起動ファイル。app と ca は zsh の語としてそのまま入る"""
    return f"""#!/bin/zsh -f
# 手元のLLMだけに通信できる状態で OpenWork を開く
{'umask 077' if private else ''}
if /usr/bin/pgrep -x -U "$UID" OpenWork > /dev/null; then echo "OpenWork を一度終了してから、もう一度開いてください"; exit 1; fi
{f'if [[ ! -r {ca} ]]; then echo "手元のLLMの証明書がありません: "{ca}; exit 1; fi' if ca else ''}
{before}
P={CLOSED}; N={','.join(hosts(s))}
/usr/bin/env -i HOME="$HOME" USER="$USER" LOGNAME="$USER" TMPDIR="$TMPDIR" PATH=/usr/bin:/bin LANG=ja_JP.UTF-8 \\
  https_proxy=$P http_proxy=$P HTTPS_PROXY=$P HTTP_PROXY=$P no_proxy=$N NO_PROXY=$N NODE_USE_ENV_PROXY=1 \\
  {f'NODE_EXTRA_CA_CERTS={ca} ' if ca else ''}OPENWORK_DESKTOP_SENTRY_DISABLED=1 \\
  /usr/bin/nohup {app}/Contents/MacOS/OpenWork --proxy-server=$P "--proxy-bypass-list={';'.join(hosts(s))}" > /dev/null 2>&1 &!
echo {done}
"""


def normal_opener(s):
    return opener(s, "/Applications/OpenWork.app", shlex.quote(s["ca_file"]) if s["ca_file"] else "", '"OpenWork を開きました。左の一覧で、このフォルダを選んでください: ${0:A:h:t}"')


def for_setup(s, app, conf):
    """限定の案件の利用者（localllm）に置く分。app と conf は、その利用者のホームからの場所"""
    sync = '/usr/bin/python3 -I ~/.local/lib/localllm/run.py sync || echo "上の案件だけ、枠を取り込めませんでした。ほかの案件は使えます"'
    return {"api_key_file": s["api_key_file"], "ca_file": s["ca_file"], "hosts": hosts(s), "opencode": opencode(s, f"~/{conf}api_key" if s["api_key_file"] else None),
            "open": opener(s, f'"$HOME/{app}"', f'"$HOME/{conf}ca.pem"' if s["ca_file"] else "",
                           '"OpenWork を開きました。作業フォルダは LocalLLM です。この窓は閉じて構いません"', sync, private=True)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root")
    ap.add_argument("--setup", nargs=2, metavar=("APP", "CONF"), help="setup_localllm.py が使う")
    a = ap.parse_args(argv)
    try:
        s = load(a.root)
    except NotConfigured:
        print("null" if a.setup else GUIDE)
        return 0
    except Bad as e:
        print(f"止めた: {e}", file=sys.stderr if a.setup else sys.stdout)
        return 1
    if text := notice(s):
        print(text, file=sys.stderr if a.setup else sys.stdout)
    if a.setup:
        print(json.dumps(for_setup(s, *a.setup)))
    else:
        for k in DEFAULTS:
            print(f"{k}: {s[k]}")
        for k in ("api_key_file", "ca_file"):
            if s[k] and not os.path.isfile(s[k]):
                print(f"注意: {k} のファイルが無い: {s[k]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
