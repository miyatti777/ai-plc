#!/usr/bin/env python3
"""plc-flow runner — フロー定義を上から順に、決定論的に実行する

.claude/flows/<name>.flow.yaml を読み、step を順に決定論的に実行する。定義の書き方は同じフォルダの README.md。
llm step は `claude -p` を決まった引数（build_llm_command）でだけ起動する。
local: true のフローは llm step を手元の Ollama で回し、Ollama ごと外へ出られない状態で実行する（local_llm.py。macOS だけ）。
no_trace: true のフローは「残さない実行」: 状態ファイルを書かず、台帳には時刻・フロー名・成否だけを書き、再開できない。
出力は result に書いた step の値を --out（リポジトリの外）にだけ書く。

使い方:
  python3 tools/plc-flow/runner.py list
  python3 tools/plc-flow/runner.py validate <flow-name>
  python3 tools/plc-flow/runner.py run <flow-name> [--input k=v ...] [--layer <Layerパス>]
  python3 tools/plc-flow/runner.py run <flow-name> --resume <run_id> [--gate-answer <選択肢>]
  python3 tools/plc-flow/runner.py run <no_trace のフロー> [--input k=v ...] --out <リポジトリの外の新しいファイル>

終了コード: 0 完了 / 2 定義・引数の検証エラー / 3 gate 承認待ち（問いと選択肢を結果の gate に出す） / 4 停止（step 失敗・予算） / 5 実行の競合
依存: Python 3.9+ と PyYAML のみ。
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid

# runner が読み込む local_llm.py の版。local_llm.py を変えたらここも変える。合わなければ起動しない
# （外へ出さないための部品が、気づかないうちに差し替わったまま動かないように）
LOCAL_LLM_SHA = "fa2864fd71b60b500a69a47eb458b3fc6e137563ab2ac99cf36ef65dc0e1264c"
HERE_DIR = os.path.dirname(os.path.realpath(__file__))


def _load_local_llm():
    """local_llm.py のバイト列を先に読んで版を確かめ、そのバイト列を実行して読み込む。
    import に任せると、確かめる前にモジュールのコードが動き、__pycache__ の pyc も使われうる。"""
    import types
    path = os.path.join(HERE_DIR, "local_llm.py")
    with open(path, "rb") as f:
        data = f.read()
    if hashlib.sha256(data).hexdigest() != LOCAL_LLM_SHA:
        sys.stdout.write(json.dumps({"status": "error", "reason": "local_llm.py が runner.py に書いた版と違います"
                                     "（LOCAL_LLM_SHA を確かめて直してください）"}, ensure_ascii=False) + "\n")
        raise SystemExit(2)
    mod = types.ModuleType("local_llm")
    mod.__file__ = path
    sys.modules["local_llm"] = mod
    exec(compile(data, path, "exec"), mod.__dict__)
    return mod


# このフォルダを読み込み元にしない（同じフォルダに置いた yaml.py などが読まれないように）
sys.path[:] = [x for x in sys.path if os.path.realpath(x or os.getcwd()) != HERE_DIR]
local_llm = _load_local_llm()

try:
    import yaml
except ImportError:
    print(json.dumps({"status": "error", "reason": "PyYAML が必要です (python3 -m pip install pyyaml)"}, ensure_ascii=False))
    sys.exit(2)

# llm の予算の上限（ドル）の既定と、設定に書ける最大。変えられるのは .ai-plc/config.yaml の plc_flow だけ（configured_budget）。
# フローの定義と引数からは変えられない
BUDGET_PER_RUN_USD = 3.0
BUDGET_PER_DAY_USD = 15.0
MAX_BUDGET_PER_RUN_USD = 50.0
MAX_BUDGET_PER_DAY_USD = 200.0
LLM_TIMEOUT_SEC = 900
SECRET_MASK = "***"
MAX_CALL_DEPTH = 3
REF_RE = re.compile(r"\$\{([^}]+)\}")
COST_RE = re.compile(r"\$([0-9]+(?:\.[0-9]+)?)")


def now_local():
    """この PC の時間帯の今。「当日」の予算も同じ時計で数える。"""
    return datetime.datetime.now().astimezone()


def new_run_id():
    return now_local().strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]


class FlowError(Exception):
    def __init__(self, reason, code=4):
        reason = scrub_secret(reason)   # 理由に入ったトークンは作る時点で伏せる（後で切られる前に）
        super().__init__(reason)
        self.reason = reason
        self.code = code


class GateWaiting(Exception):
    """gate（呼び先の gate を含む）の承認待ち。gate は人に見せる問いと選択肢。"""
    def __init__(self, step_id, gate=None):
        self.step_id = step_id
        self.gate = gate


class GateRejected(FlowError):
    """gate で却下された。この run は --resume で覆せない。"""
    def __init__(self, reason, step_id):
        super().__init__(reason, 4)
        self.step_id = step_id


# ---------- llm 起動の型 ----------

def llm_denied_tools(root):
    """llm step に読ませない場所と、起動させないツール。鍵・Claude の記録・リポジトリの .env と settings。
    Claude Code の許可の書き方では、絶対パスを斜線2本で書く（`//` + 先頭の / を除いたパス）。"""
    r = root.strip("/")
    return ("Read(~/.ssh/**) Read(~/.aws/**) Read(~/.gnupg/**) Read(~/.claude/**) "
            f"Read(//{r}/**/.env) Read(//{r}/**/.env.*) Read(//{r}/.claude/settings*.json) Agent")


def llm_executable():
    """テスト用に PLC_FLOW_LLM_CMD で実行ファイルだけを差し替える。引数は差し替えない（固定形をテストで確かめるため）。"""
    return os.environ.get("PLC_FLOW_LLM_CMD") or "claude"


def build_llm_command(root, prompt, tools="none", max_budget=BUDGET_PER_RUN_USD):
    """固定形: 共通引数＋共通の拒否。tools='read' のときだけ読み取りの型（Read Grep Glob）を足す。
    --max-budget-usd は 1 run の残り。"""
    budget = f"{max(max_budget, 0.01):.2f}"
    if budget.endswith(".00"):
        budget = budget[:-3]
    cmd = [llm_executable(), "-p",
           "--output-format", "json", "--model", "opus", "--effort", "low",
           "--max-budget-usd", budget, "--permission-mode", "dontAsk",
           "--restricted", "--strict-mcp-config",
           "--disallowedTools", llm_denied_tools(root)]
    if tools == "read":
        cmd += ["--allowedTools", "Read Grep Glob"]
    # 命令文は `--` の後ろに置き、`-` で始まる命令文が引数として読まれないようにする
    return cmd + ["--", prompt]


def check_llm_auth(root):
    """起動の前に、サブスクのログインで動くことを確かめる。
    受け入れるのは2経路: キーチェーン（authMethod claude.ai）と、トークン経路（env に
    CLAUDE_CODE_OAUTH_TOKEN があり authMethod が oauth_token。`claude setup-token` で作ったもの）。
    トークンの値はここでも文面に出さない。"""
    if os.environ.get("ANTHROPIC_API_KEY"):
        raise FlowError("ANTHROPIC_API_KEY が設定されています。claude -p はサブスクのログインでだけ起動します")
    try:
        p = subprocess.run([llm_executable(), "auth", "status"], cwd=root, capture_output=True, text=True, timeout=60)
        method = json.loads(p.stdout).get("authMethod")
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired) as e:
        raise FlowError(f"claude auth status を確かめられません: {e}")
    if method == "claude.ai":
        return
    if method == "oauth_token" and os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return
    raise FlowError(f"claude の authMethod が claude.ai でも oauth_token（トークン経由）でもありません（{method}）。起動しません")


def scrub_secret(text):
    """env のトークン値がテキストに混ざっていたら伏せる（台帳・状態・出力に値を残さない）。
    llm の失敗理由には stderr の末尾が入るため、ファイルへ書く直前と出力の直前で必ず通す。"""
    tok = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
    if tok and isinstance(text, str) and tok in text:
        return text.replace(tok, "***")
    return text


def md_cell(value):
    """表の1マスに入れる文字列。改行と | で表が崩れないようにする。"""
    return str(value).replace("\r", " ").replace("\n", " ").replace("|", "｜")


# ---------- 参照 ${...} ----------

def parse_ref(body):
    parts = body.strip().split(".")
    if parts[0] == "inputs" and len(parts) >= 2:
        return ("inputs", parts[1], parts[2:])
    if parts[0] == "steps" and len(parts) >= 3 and parts[2] == "output":
        return ("steps", parts[1], parts[3:])
    raise FlowError(f"参照の形が不正です: ${{{body}}}", 2)


def resolve_ref(body, ctx):
    kind, key, rest = parse_ref(body)
    if kind == "inputs":
        if key not in ctx["inputs"]:
            raise FlowError(f"未定義の inputs 参照です: {key}", 2)
        val = ctx["inputs"][key]
    else:
        st = ctx["steps"].get(key)
        if st is None or st.get("status") != "done":
            raise FlowError(f"未完了 step の参照です: {key}", 2)
        val = st.get("output")
    for p in rest:
        if isinstance(val, dict) and p in val:
            val = val[p]
        else:
            raise FlowError(f"参照先にキーがありません: {body} の {p}", 2)
    if kind == "steps" and st.get("output_masked") and SECRET_MASK in json.dumps(val, ensure_ascii=False):
        raise FlowError(f"{body} は秘密の値を含むため、状態ファイルに残していません。再開では使えないので、始めからもう一度回してください", 2)
    return val


def render(value, ctx):
    """文字列中の ${...} を差し替える。文字列全体が単一参照なら型を保って返す。"""
    if isinstance(value, str):
        m = REF_RE.fullmatch(value.strip())
        if m:
            return resolve_ref(m.group(1), ctx)
        def sub(mm):
            v = resolve_ref(mm.group(1), ctx)
            return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        return REF_RE.sub(sub, value)
    if isinstance(value, list):
        return [render(v, ctx) for v in value]
    if isinstance(value, dict):
        return {k: render(v, ctx) for k, v in value.items()}
    return value


def collect_refs(value, acc):
    if isinstance(value, str):
        for m in REF_RE.finditer(value):
            acc.append(m.group(1))
    elif isinstance(value, list):
        for v in value:
            collect_refs(v, acc)
    elif isinstance(value, dict):
        for v in value.values():
            collect_refs(v, acc)


# ---------- when の制限文法 ----------

TOKEN_RE = re.compile(r"\s*(?:(\$\{[^}]+\})|('[^']*')|(==|!=|\()|(\))|(\b(?:and|or|not|in|true|false)\b)|([0-9]+(?:\.[0-9]+)?))")


def tokenize_when(expr):
    tokens, i = [], 0
    while i < len(expr):
        m = TOKEN_RE.match(expr, i)
        if not m or m.end() == i:
            raise FlowError(f"when の文法エラーです: {expr}", 2)
        i = m.end()
        ref, s, op, rp, kw, num = m.groups()
        if ref:
            tokens.append(("ref", ref[2:-1]))
        elif s:
            tokens.append(("lit", s[1:-1]))
        elif op == "(":
            tokens.append(("lp", "("))
        elif op:
            tokens.append(("op", op))
        elif rp:
            tokens.append(("rp", ")"))
        elif kw:
            if kw in ("true", "false"):
                tokens.append(("lit", kw == "true"))
            else:
                tokens.append(("kw", kw))
        elif num:
            tokens.append(("lit", float(num) if "." in num else int(num)))
    return tokens


class WhenParser:
    def __init__(self, tokens, ctx):
        self.toks, self.pos, self.ctx = tokens, 0, ctx

    def peek(self):
        return self.toks[self.pos] if self.pos < len(self.toks) else (None, None)

    def take(self):
        t = self.peek()
        self.pos += 1
        return t

    def parse(self):
        v = self.p_or()
        if self.pos != len(self.toks):
            raise FlowError("when の文法エラーです（末尾に余り）", 2)
        return bool(v)

    def p_or(self):
        v = self.p_and()
        while self.peek() == ("kw", "or"):
            self.take()
            v = bool(v) or bool(self.p_and())
        return v

    def p_and(self):
        v = self.p_not()
        while self.peek() == ("kw", "and"):
            self.take()
            v = bool(v) and bool(self.p_not())
        return v

    def p_not(self):
        if self.peek() == ("kw", "not"):
            self.take()
            return not self.p_not()
        return self.p_cmp()

    def p_cmp(self):
        left = self.p_primary()
        t, val = self.peek()
        if (t == "op" and val in ("==", "!=")) or (t == "kw" and val == "in"):
            self.take()
            right = self.p_primary()
            if val == "==":
                return left == right
            if val == "!=":
                return left != right
            try:
                return left in right
            except TypeError:
                raise FlowError("when の in の右辺が列ではありません", 2)
        return left

    def p_primary(self):
        t, val = self.take()
        if t == "ref":
            return resolve_ref(val, self.ctx)
        if t == "lit":
            return val
        if t == "lp":
            v = self.p_or()
            if self.take() != ("rp", ")"):
                raise FlowError("when の括弧が閉じていません", 2)
            return v
        raise FlowError("when の文法エラーです", 2)


def eval_when(expr, ctx):
    if not isinstance(expr, str):
        return bool(expr)
    return WhenParser(tokenize_when(expr), ctx).parse()


# ---------- スキーマ検証（JSON Schema の部分集合） ----------

def validate_schema(value, schema, path="$"):
    errs = []
    if not isinstance(schema, dict):
        return errs
    t = schema.get("type")
    type_map = {"object": dict, "array": list, "string": str, "boolean": bool,
                "number": (int, float), "integer": int}
    if t in type_map:
        ok = isinstance(value, type_map[t]) and not (t in ("number", "integer") and isinstance(value, bool))
        if not ok:
            return [f"{path}: 型が {t} ではありません"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: enum の値ではありません")
    if t == "object" and isinstance(value, dict):
        for req in schema.get("required", []):
            if req not in value:
                errs.append(f"{path}: 必須キー {req} がありません")
        for k, sub in schema.get("properties", {}).items():
            if k in value:
                errs += validate_schema(value[k], sub, f"{path}.{k}")
    if t == "array" and isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errs += validate_schema(item, schema["items"], f"{path}[{i}]")
    return errs


# ---------- 定義の読み込みと検証 ----------

def flows_dir(root):
    return os.path.join(root, ".claude", "flows")


FLOW_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def flow_path(root, name):
    """フローは .claude/flows/<名前>.flow.yaml だけ。パスや .yaml の指定は受けない
    （誰でも書ける場所の YAML を定義として実行させないため）。"""
    if not isinstance(name, str) or not FLOW_NAME_RE.match(name):
        raise FlowError(f"フロー名は英数字・-・_ だけで書いてください（.claude/flows の名前。パスは使えません）: {name}", 2)
    return os.path.join(flows_dir(root), f"{name}.flow.yaml")


def load_flow(root, name):
    path = flow_path(root, name)
    if not os.path.exists(path):
        raise FlowError(f"フロー定義が見つかりません: {path}", 2)
    try:
        with open(path, encoding="utf-8") as f:
            defn = yaml.safe_load(f)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise FlowError(f"フロー定義の YAML を読めません: {path}: {e}", 2)
    if not isinstance(defn, dict):
        raise FlowError(f"フロー定義が mapping ではありません: {path}", 2)
    defn["_path"] = path
    return defn


def shape_errors(defn):
    """欄の形（mapping・一覧・文字）の誤り。ここを通った定義だけを、中身の検査に渡す。"""
    errs = []
    if "name" in defn and not isinstance(defn["name"], str):
        errs.append("name は文字で書いてください")
    inputs = defn.get("inputs")
    if inputs is not None and not isinstance(inputs, dict):
        errs.append("inputs は「名前: {type: …}」の形で書いてください")
    for k, spec in (inputs.items() if isinstance(inputs, dict) else ()):
        if not isinstance(k, str) or not (spec is None or isinstance(spec, dict)):
            errs.append(f"inputs.{k} は「名前: {{type: …}}」の形で書いてください")
    if defn.get("ledger") is not None and not isinstance(defn["ledger"], dict):
        errs.append("ledger は {layer: <Layer のパス>} の形で書いてください")
    for i, st in enumerate(defn["steps"], 1):
        if not isinstance(st, dict):
            errs.append(f"{i} 番目の step は「id: … / type: …」の形で書いてください")
            continue
        sid = st.get("id")
        if sid and not isinstance(sid, str):
            errs.append(f"{i} 番目の step の id は文字で書いてください（数は引用符で囲む）")
        t = st.get("timeout_sec")
        if t is not None and (isinstance(t, bool) or not isinstance(t, int) or t < 1):
            errs.append(f"{sid}: timeout_sec は 1 以上の整数（秒）で書いてください")
        if st.get("type") == "call" and st.get("flow") and not isinstance(st["flow"], str):
            errs.append(f"{sid}: call の flow は名前（文字）で書いてください")
        if st.get("with") is not None and not isinstance(st["with"], dict):
            errs.append(f"{sid}: with は「子の inputs の名前: 値」の形で書いてください")
        if st.get("type") == "gate" and st.get("options") is not None:
            o = st["options"]
            if not isinstance(o, list) or not o or not all(isinstance(x, str) and x for x in o):
                errs.append(f"{sid}: gate の options は1つ以上の文字の配列で書いてください（yes / no / on / off / true / false と数は、YAML で文字にならないので引用符で囲む）")
    return errs


def validate_flow(root, defn, depth=0, seen=None):
    try:
        _validate_flow(root, defn, depth, seen)
    except RecursionError:
        raise FlowError("定義検証エラー: 定義の中の参照（YAML の & と *）が循環しています", 2)


def _validate_flow(root, defn, depth=0, seen=None):
    seen = seen or set()
    errs = []
    name = defn.get("name")
    if not name:
        errs.append("name がありません")
    steps = defn.get("steps")
    if not isinstance(steps, list) or not steps:
        errs.append("steps が空です")
        raise FlowError("定義検証エラー: " + "; ".join(errs), 2)
    errs += shape_errors(defn)
    if errs:
        raise FlowError("定義検証エラー: " + "; ".join(errs), 2)
    ids = set()
    for st in steps:
        sid = st.get("id")
        if not sid:
            errs.append("step に id がありません")
            continue
        if sid in ids:
            errs.append(f"step id が重複しています: {sid}")
        ids.add(sid)
        if st.get("type") not in ("script", "llm", "gate", "call"):
            errs.append(f"{sid}: type が不正です: {st.get('type')}")
    llm_ids = {st.get("id") for st in steps if st.get("type") == "llm"}
    is_local = defn.get("local") is True
    if "local" in defn and not isinstance(defn.get("local"), bool):
        errs.append("local は true / false で書いてください")
    no_trace = defn.get("no_trace") is True
    if "no_trace" in defn and not isinstance(defn.get("no_trace"), bool):
        errs.append("no_trace は true / false で書いてください")
    if is_local != no_trace:
        # 片方だけだと、中身がクラウドへ出る（no_trace だけ）か Flow に残る（local だけ）。組で使う
        errs.append("local: true と no_trace: true は組で使います（外へ出さない・残さないの両方が要るため）")
    result = defn.get("result")
    if result is not None:
        if not no_trace:
            errs.append("result（--out に書く値）は no_trace: true のフローで使います")
        elif not isinstance(result, dict) or not isinstance(result.get("step"), str) or not isinstance(result.get("field"), str):
            errs.append("result は {step: <step id>, field: <出力の項目>} で書いてください")
        elif result["step"] not in {st.get("id") for st in steps}:
            errs.append(f"result の step がありません: {result['step']}")
    input_names = set((defn.get("inputs") or {}).keys())
    for st in steps:
        refs = []
        collect_refs({k: v for k, v in st.items() if k != "when"}, refs)
        if "when" in st:
            collect_refs(st["when"], refs)
        for body in refs:
            try:
                kind, key, _ = parse_ref(body)
            except FlowError as e:
                errs.append(f"{st.get('id')}: {e.reason}")
                continue
            if kind == "inputs" and key not in input_names:
                errs.append(f"{st.get('id')}: inputs.{key} は宣言されていません")
            if kind == "steps" and key not in ids:
                errs.append(f"{st.get('id')}: steps.{key} は存在しません")
        if st.get("type") == "script":
            run = st.get("run")
            if not isinstance(run, list) or not run:
                errs.append(f"{st.get('id')}: script の run は非空の配列で書いてください")
            else:
                # ガードレール「LLM が実行時にコマンドを生成しない」を定義の検証で強制する
                head_refs = []
                collect_refs(run[0], head_refs)
                if head_refs:
                    errs.append(f"{st.get('id')}: script の run の先頭（実行するコマンド）に参照は書けません")
                run_refs = []
                collect_refs(run, run_refs)
                for body in run_refs:
                    try:
                        kind, key, _ = parse_ref(body)
                    except FlowError:
                        continue
                    if kind == "steps" and key in llm_ids:
                        errs.append(f"{st.get('id')}: llm の出力（steps.{key}）を script の run に渡せません")
            cwd = st.get("cwd")
            if cwd:
                cwd_refs = []
                collect_refs(cwd, cwd_refs)
                real_root = os.path.realpath(root)
                ap = os.path.realpath(os.path.join(root, str(cwd)))
                if cwd_refs or os.path.commonpath([real_root, ap]) != real_root:
                    errs.append(f"{st.get('id')}: cwd がリポジトリ外です（参照は使えません）")
        if st.get("type") == "gate":
            options = st.get("options") or ["承認", "却下"]
            reject = st.get("reject")
            if reject is None and "却下" not in options:
                errs.append(f"{st.get('id')}: options に「却下」が無いときは、止める選択肢を reject に書いてください（無ければ reject: []）")
            if reject is not None and (not isinstance(reject, list) or any(r not in options for r in reject)):
                errs.append(f"{st.get('id')}: reject は options の中の選択肢の配列で書いてください")
            option_refs, prompt_refs = [], []
            collect_refs(options, option_refs)
            if option_refs:
                errs.append(f"{st.get('id')}: gate の options に参照は書けません")
            # 問いは画面・状態ファイル・結果の JSON に出るので、秘密の inputs を入れない
            collect_refs(st.get("prompt"), prompt_refs)
            for body in prompt_refs:
                try:
                    kind, key, _ = parse_ref(body)
                except FlowError:
                    continue
                if kind == "inputs" and key in secret_keys(defn):
                    errs.append(f"{st.get('id')}: 秘密の inputs.{key} は gate の prompt に入れられません")
        if st.get("type") == "llm":
            # 秘密の inputs を命令文に入れない（claude の記録・状態ファイルに残るため）
            llm_refs = []
            collect_refs(st.get("prompt"), llm_refs)
            for body in llm_refs:
                try:
                    kind, key, _ = parse_ref(body)
                except FlowError:
                    continue
                if kind == "inputs" and key in secret_keys(defn):
                    errs.append(f"{st.get('id')}: 秘密の inputs.{key} は llm の prompt に入れられません")
            if not isinstance(st.get("output_schema"), dict):
                errs.append(f"{st.get('id')}: llm には output_schema が必須です")
            if st.get("retries", 1) not in (0, 1):
                errs.append(f"{st.get('id')}: llm の retries は 0 か 1 です")
            provider = st.get("provider", "claude")
            if provider not in ("claude", "ollama"):
                errs.append(f"{st.get('id')}: llm の provider は claude / ollama のどちらかです")
            elif provider == "claude":
                if "model" in st:
                    errs.append(f"{st.get('id')}: 起動の引数を固定しているため model は指定できません")
                if st.get("tools", "none") not in ("none", "read"):
                    errs.append(f"{st.get('id')}: llm の tools は none / read のどちらかです（書き込みやコマンドの実行はできません）")
                if is_local:
                    errs.append(f"{st.get('id')}: local: true のフローでは claude の llm は使えません（provider: ollama にする）")
            else:
                if not is_local:
                    errs.append(f"{st.get('id')}: provider: ollama は local: true のフローでだけ使えます（外へ出られない状態で回すため）")
                model = st.get("model")
                if not isinstance(model, str) or not local_llm.MODEL_NAME.fullmatch(model) or "cloud" in model:
                    errs.append(f"{st.get('id')}: ollama の model にローカルのモデル名を書いてください（cloud を含まない）")
                if st.get("tools", "none") != "none":
                    errs.append(f"{st.get('id')}: ollama の llm は tools を使えません")
                opts = st.get("options") or {}
                if not isinstance(opts, dict) or any(k not in ("num_ctx", "temperature", "num_predict") for k in opts):
                    errs.append(f"{st.get('id')}: ollama の options に書けるのは num_ctx / temperature / num_predict だけです")
                elif any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in opts.values()) or \
                        any(not isinstance(opts.get(k, 1), int) for k in ("num_ctx", "num_predict")):
                    errs.append(f"{st.get('id')}: ollama の options の値は数で書いてください（num_ctx・num_predict は整数）")
        if st.get("type") == "call":
            target = st.get("flow")
            if not target:
                errs.append(f"{st.get('id')}: call に flow がありません")
            elif depth + 1 > MAX_CALL_DEPTH:
                errs.append(f"{st.get('id')}: call の段数が上限 {MAX_CALL_DEPTH} を超えます")
            elif target in seen:
                errs.append(f"{st.get('id')}: call が循環しています: {target}")
            else:
                try:
                    sub = load_flow(root, target)
                    validate_flow(root, sub, depth + 1, seen | {name})
                except FlowError as e:
                    errs.append(f"{st.get('id')}: 呼び先の検証エラー: {e.reason}")
                    sub = None
                if sub is not None and (sub.get("local") is True) != is_local:
                    errs.append(f"{st.get('id')}: local のフローとそうでないフローは call でつなげません（{target}）")
                if sub is not None and (sub.get("no_trace") is True) != no_trace:
                    errs.append(f"{st.get('id')}: no_trace のフローとそうでないフローは call でつなげません（{target}）")
                parent_secrets = secret_keys(defn)
                for wkey, wval in (st.get("with") or {}).items():
                    wrefs = []
                    collect_refs(wval, wrefs)
                    for body in wrefs:
                        try:
                            kind, key, _ = parse_ref(body)
                        except FlowError:
                            continue
                        # llm の出力を子フローへ渡さない（子の script のコマンドに届く抜け道を塞ぐ）
                        if kind == "steps" and key in llm_ids:
                            errs.append(f"{st.get('id')}: llm の出力（steps.{key}）を call の with に渡せません")
                        # 秘密の inputs は、子でも secret の inputs で受ける
                        if kind == "inputs" and key in parent_secrets and sub is not None and wkey not in secret_keys(sub):
                            errs.append(f"{st.get('id')}: 秘密の inputs.{key} を渡す子の inputs.{wkey} にも secret: true が要ります")
    if errs:
        raise FlowError("定義検証エラー: " + "; ".join(errs), 2)


# ---------- 台帳と予算 ----------

def plc_flow_config(root):
    """`.ai-plc/config.yaml` の `plc_flow` の値（無ければ None）。"""
    path = os.path.join(root, ".ai-plc", "config.yaml")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            conf = yaml.safe_load(f)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise FlowError(f".ai-plc/config.yaml を読めません: {e}", 2)
    return conf.get("plc_flow") if isinstance(conf, dict) else None


def configured_budget(root):
    """llm の予算の上限 (1回の run, 1日)。`.ai-plc/config.yaml` の `plc_flow.budget_per_run_usd`・`budget_per_day_usd`。
    書いていなければ既定。使えない値は、既定に戻さずに止める（上限を決めたつもりで違う額が使われないように）。"""
    where = ".ai-plc/config.yaml の plc_flow"
    section = plc_flow_config(root)
    if section is None:
        section = {}
    if not isinstance(section, dict):
        raise FlowError(f"{where} は「項目: 値」の形で書いてください", 2)
    limits = {"budget_per_run_usd": (BUDGET_PER_RUN_USD, MAX_BUDGET_PER_RUN_USD),
              "budget_per_day_usd": (BUDGET_PER_DAY_USD, MAX_BUDGET_PER_DAY_USD)}
    unknown = [str(k) for k in section if "budget" in str(k).lower() and k not in limits]   # 書き間違いを既定の額で動かさない
    if unknown:
        raise FlowError(f"{where} の {'・'.join(unknown)} は知らない項目です。予算の上限は budget_per_run_usd・budget_per_day_usd に書いてください", 2)
    values = []
    for key, (default, most) in limits.items():
        v = section.get(key, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.01 <= v <= most:
            raise FlowError(f"{where}.{key} は 0.01 以上 {most:g} 以下の数（ドル）で書いてください（書かなければ {default:g}）", 2)
        values.append(float(v))
    if values[0] > values[1]:
        raise FlowError(f"{where} の budget_per_run_usd（{values[0]:g}）が budget_per_day_usd（{values[1]:g}）より大きくなっています。"
                        "1回の上限を下げるか、1日の上限を上げてください", 2)
    return tuple(values)


def configured_ledger_layer(root):
    """既定の台帳の Layer。`plc_flow.ledger_layer`（無ければ None）。"""
    section = plc_flow_config(root)
    layer = section.get("ledger_layer") if isinstance(section, dict) else None
    if layer is None:
        return None
    if not isinstance(layer, str) or not layer.strip():
        raise FlowError(".ai-plc/config.yaml の plc_flow.ledger_layer は Layer のパス（文字列）で書いてください", 2)
    return layer.strip()


def ledger_dir(root, layer_arg, defn):
    """台帳の置き場所。当日の合算（Flow/**/Documents/claude_p_runs.md）から抜けないよう、
    リポジトリの Flow/ の下の Layer の Documents に限る。"""
    layer = layer_arg or (defn.get("ledger") or {}).get("layer") or configured_ledger_layer(root)
    if not layer:
        raise FlowError("台帳の Layer が決まっていません。--layer で Flow/ の下の Layer を指定してください"
                        "（既定は .ai-plc/config.yaml の plc_flow.ledger_layer に書けます）", 2)
    base = layer if os.path.isabs(layer) else os.path.join(root, layer)
    docs = os.path.join(base, "Documents")
    flow_root = os.path.realpath(os.path.join(root, "Flow"))
    real_docs = os.path.realpath(docs)
    if os.path.commonpath([flow_root, real_docs]) != flow_root or real_docs == flow_root:
        raise FlowError(f"台帳の Layer は Flow/ の下に置いてください: {layer}", 2)
    if not os.path.isdir(base):
        raise FlowError(f"台帳の Layer のフォルダがありません: {layer}", 2)
    return docs


COST_HEADER_WORDS = ("費用", "使用量", "usage", "cost")
NUM_RE = re.compile(r"\$?\s*([0-9]+(?:\.[0-9]+)?)")
SEP_CELL_RE = re.compile(r"^:?-{3,}:?$")
# 行の中の最初の日付（2099-01-31・2099/01/31・20990131T…）を、その行の日付とみなす
DATE_RE = re.compile(r"(?<!\d)(20\d{2})[-/]?([01]\d)[-/]?([0-3]\d)(?=[T\s_|]|$|\b)")


def row_cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def today_claude_cost(root, per_run=BUDGET_PER_RUN_USD):
    """全 Layer の claude_p_runs.md の当日分の使用量を合計する。
    表ごとに見出しから使用量の列（費用・使用量・usage・cost）を探す。見出しの無い行は最後のマスの $数字。
    当日の行で使用量が読めないものは、1回の上限（既定より下げていれば既定の額）と数える（少なく数えない側）。"""
    unknown = max(per_run, BUDGET_PER_RUN_USD)
    today = now_local().strftime("%Y-%m-%d")
    total = 0.0
    for path in glob.glob(os.path.join(root, "Flow", "**", "Documents", "claude_p_runs.md"), recursive=True):
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except (OSError, UnicodeDecodeError):   # 0 と数えると、上限を越えて使いうる
            raise FlowError(f"費用の記録を読めないため、当日の合算を確かめられません: {os.path.relpath(path, root)}")
        cost_idx = None
        for line in lines:
            if not line.lstrip().startswith("|"):
                cost_idx = None  # 表の外に出たら、次の表の見出しを読み直す
                continue
            cells = row_cells(line)
            if all(SEP_CELL_RE.match(c) for c in cells if c):
                continue
            row_date = None
            for c in cells:
                dm = DATE_RE.search(c)
                if dm:
                    row_date = f"{dm.group(1)}-{dm.group(2)}-{dm.group(3)}"
                    break
            if row_date is None:
                # 日付の無い行は見出し（使用量の列を探す）。データ行に日付が無ければ数えようがないので見出し扱い
                found = [i for i, c in enumerate(cells) if any(w in c.lower() for w in COST_HEADER_WORDS)]
                cost_idx = found[0] if found else None
                continue
            if row_date != today:
                continue
            if cost_idx is not None and cost_idx < len(cells):
                m = NUM_RE.search(cells[cost_idx])
            else:
                m = COST_RE.search(cells[-1])
            total += float(m.group(1)) if m else unknown
    return total


def flow_uses_llm(root, defn, depth=0):
    """フロー（call で呼ぶ子フローも含む）に claude の llm step があるか（Ollama の分は予算に数えない）。"""
    if depth > MAX_CALL_DEPTH:
        return False
    for st in defn.get("steps") or []:
        if st.get("type") == "llm" and st.get("provider", "claude") == "claude":
            return True
        if st.get("type") == "call" and st.get("flow"):
            try:
                if flow_uses_llm(root, load_flow(root, st["flow"]), depth + 1):
                    return True
            except FlowError:
                continue
    return False


def budget_block_reason(root, defn, limits, used=0.0):
    """開始・再開の前の予算の確かめ。止めるなら理由、進めてよければ None。limits は configured_budget の値、used は
    この run がもう使った額。llm を含むフローは「当日の合算＋この run で使える残り」が1日の上限を超えるなら始めない。"""
    per_run, per_day = limits
    run_remaining = per_run - used
    try:
        spent = today_claude_cost(root, per_run)
    except FlowError:
        if flow_uses_llm(root, defn):
            raise
        return None
    if spent >= per_day:
        return f"当日の claude-p 合算（${spent:.2f}）が予算枠 ${per_day:g} に達しています"
    if flow_uses_llm(root, defn) and run_remaining > 0 and spent + run_remaining > per_day:
        return f"当日の claude-p 合算（${spent:.2f}）に、この run の上限の残り ${run_remaining:.2f} を足すと予算枠 ${per_day:g} を超えます"
    return None


class FileLock:
    """O_EXCL で作るロックファイル。持ち主のプロセスが居なければ古いものとして取り直す。"""
    def __init__(self, path, what):
        self.path, self.what, self.held = path, what, False

    def acquire(self):
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                try:
                    with open(self.path, encoding="utf-8") as f:
                        pid = int(f.read().strip() or "0")
                except (OSError, ValueError):
                    pid = 0
                if pid > 0 and pid_alive(pid):
                    raise FlowError(f"{self.what} が実行中です（pid {pid}）", 5)
                if pid <= 0 and self.just_made():
                    raise FlowError(f"{self.what} をほかの実行が始めたところです。少し待ってからやり直してください", 5)
                try:
                    os.remove(self.path)
                except FileNotFoundError:
                    pass
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
            self.held = True
            return self
        raise FlowError(f"{self.what} のロックを取れません: {self.path}", 5)

    def just_made(self):
        """作られてすぐか（番号を書く前のロックを、古いものと取り違えて消さないため）。"""
        try:
            return time.time() - os.stat(self.path).st_mtime < 10
        except OSError:
            return False

    def release(self):
        if self.held:
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass
            self.held = False


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def last_table_header(text):
    """ファイルの最後の表の見出しの行（無ければ None）。"""
    header, in_table = None, False
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            if not in_table:
                header = line.strip()
            in_table = True
        else:
            in_table = False
    return header


def append_md_row(path, header, row):
    """行を足す。最後の表の見出しが自分の見出しと違えば、自分の見出しで新しい表を始める
    （別の形の表に列のずれた行を足して、当日の合算が誤って読むのを防ぐ）。"""
    row = scrub_secret(row)   # 台帳にトークンの値を残さない
    os.makedirs(os.path.dirname(path), exist_ok=True)
    exists = os.path.exists(path)
    own = [l.strip() for l in header.splitlines() if l.lstrip().startswith("|")][0]
    prefix = ""
    if exists:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if last_table_header(text) != own:
            table = "\n".join(l for l in header.splitlines() if l.lstrip().startswith("|")) + "\n"
            prefix = ("" if text.endswith("\n") or not text else "\n") + "\n" + table
    with open(path, "a", encoding="utf-8") as f:
        if not exists:
            f.write(header)
        f.write(prefix + row + "\n")


FLOW_RUNS_HEADER = "> plc-flow の実行台帳（runner が追記）\n\n| 日時 | run_id | フロー | 引数 | 結果 | llm費用 |\n|---|---|---|---|---|---|\n"
CLAUDE_RUNS_HEADER = "> claude -p の控え（plc-flow の runner が追記）\n\n| 日時 | run_id | kind | 手順書 | 結果 | 費用 |\n|---|---|---|---|---|---|\n"


# ---------- 実行 ----------

def secret_keys(defn):
    return {k for k, spec in (defn.get("inputs") or {}).items() if isinstance(spec, dict) and spec.get("secret")}


def masked_inputs(defn, inputs):
    keys = secret_keys(defn)
    return {k: (SECRET_MASK if k in keys else v) for k, v in inputs.items()}


def value_texts(value):
    """値を文にした形。type: number の値は 987654.0 になるので、整数で書いた 987654 も足す。"""
    texts = {str(value)}
    if isinstance(value, float) and value.is_integer():
        texts.add(str(int(value)))
    return texts


def secret_forms(value):
    """秘密の値が文の中に現れうる形（そのまま・前後の空白を落とした形・引用符や改行を書き換えた形）。長い順。"""
    texts = value_texts(value)
    texts |= {t.replace("\r\n", "\n").replace("\r", "\n") for t in texts}   # 出力を読むときに改行がそろえられる
    texts |= {t.strip() for t in texts}
    forms = {f for t in texts for f in (t, repr(t)[1:-1], json.dumps(t)[1:-1], json.dumps(t, ensure_ascii=False)[1:-1])}
    return sorted((f for f in forms if f), key=len, reverse=True)


def mask_values(value, forms):
    """文・一覧・mapping の中の秘密の値を伏せる（mapping のキーも）。数は、秘密の値そのもののときだけ伏せる。"""
    if isinstance(value, str):
        for f in forms:
            value = value.replace(f, SECRET_MASK)
        return value
    if isinstance(value, list):
        return [mask_values(v, forms) for v in value]
    if isinstance(value, dict):
        return {mask_values(k, forms): mask_values(v, forms) for k, v in value.items()}
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value_texts(value) & set(forms):
        return SECRET_MASK
    return value


CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def gate_text(value):
    """gate の問いを人に見せる文にする。端末の表示や文字の並びを変える文字は外す（中身が隠れないように）。"""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return CONTROL_RE.sub("", text)


class Runner:
    def __init__(self, root, defn, inputs, layer_arg, non_interactive, state=None, run_id=None, ledger=None, secrets=(),
                 run_limit=BUDGET_PER_RUN_USD):
        self.root = root
        self.defn = defn
        self.gate = None                 # 承認待ちのとき、人に見せる問いと選択肢
        self.parent_secrets = list(secrets)  # 親のフローの秘密の値（script の出力を通して届くことがある）
        self.non_interactive = non_interactive
        # call の子は親の台帳をそのまま使う（子の定義や既定の Layer で決め直さない）
        self.ledger = ledger if ledger is not None else ledger_dir(root, layer_arg, defn)
        self.state_dir = os.path.join(self.ledger, "flow_runs")
        self.no_trace = defn.get("no_trace") is True
        self.out_path = None
        if not self.no_trace:
            os.makedirs(self.state_dir, exist_ok=True)
        self.run_limit = run_limit      # 1回の上限（設定の値。call の子にも同じ値を渡す）
        self.run_budget = run_limit     # この run で使える額（call の子では、親の残り）
        self._auth_checked = False
        if state is not None:
            self.state = state
            self.run_id = state["run_id"]
        else:
            self.run_id = run_id or new_run_id()
            self.state = {
                "run_id": self.run_id, "flow": defn["name"], "inputs": inputs,
                "status": "running", "steps": {}, "llm_cost_usd": 0.0,
                "started_at": now_local().strftime("%Y-%m-%d %H:%M"),
                # 秘密の inputs は伏せた値で数える（hash から秘密を推せないように）
                "inputs_hash": hashlib.sha256(json.dumps({"flow": defn["name"], "inputs": mask_values(masked_inputs(defn, inputs), self.parent_forms())}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16],
            }
        self.ctx = {"inputs": self.state["inputs"], "steps": self.state["steps"]}

    def parent_forms(self):
        return [f for v in self.parent_secrets for f in secret_forms(v)]

    def secret_values(self):
        keys = secret_keys(self.defn)
        own = [v for k, v in self.state["inputs"].items() if k in keys and not isinstance(v, bool) and v not in (None, "", SECRET_MASK)]
        return self.parent_secrets + own

    def mask(self, value):
        """秘密の inputs の値とトークンを伏せる。文を切る前に通す（切れた値は一致せず、伏せられない）。"""
        forms = sorted({f for v in self.secret_values() for f in secret_forms(v)}, key=len, reverse=True)
        return mask_values(scrub_secret(value), forms)

    def clean_reason(self, text):
        """停止の理由を、残してよい形にする（秘密を伏せ、リポジトリの場所を相対の形にする）。"""
        text = self.mask(str(text))
        for r in sorted({self.root, os.path.realpath(self.root)}, key=len, reverse=True):
            text = text.replace(r.rstrip(os.sep) + os.sep, "")
        return text

    def set_inputs(self, inputs):
        self.state["inputs"] = inputs
        self.ctx["inputs"] = inputs

    def state_path(self):
        return os.path.join(self.state_dir, f"{self.run_id}.json")

    def save(self):
        """状態ファイルを原子的に書く（一時ファイル → os.replace）。秘密の inputs は伏せる。
        残さない実行（no_trace）では書かない。途中の値はメモリにだけある。"""
        if self.no_trace:
            return
        self.state["updated_at"] = now_local().strftime("%Y-%m-%d %H:%M:%S")
        data = dict(self.state)
        data["inputs"] = mask_values(masked_inputs(self.defn, self.state["inputs"]), self.parent_forms())
        data["steps"] = {}
        for sid, rec in self.state["steps"].items():
            kept = {k: self.mask(v) if k in ("output", "gate_prompt") else self.clean_reason(v) if k == "error" else v for k, v in rec.items()}
            if "output" in rec and kept["output"] != rec["output"]:
                kept["output_masked"] = True   # 再開のとき、伏せた値を本物として使わないための印
            data["steps"][sid] = kept
        tmp = self.state_path() + f".tmp{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(scrub_secret(json.dumps(data, ensure_ascii=False, indent=1)))
        os.replace(tmp, self.state_path())

    def check_conflict(self):
        for path in glob.glob(os.path.join(self.state_dir, "*.json")):
            if os.path.basename(path) == f"{self.run_id}.json":
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    other = json.load(f)
            except (OSError, ValueError):
                continue
            if other.get("inputs_hash") == self.state["inputs_hash"] and other.get("status") in ("running", "gate_waiting"):
                raise FlowError(f"同じフロー・同じ引数の run が未完了です: {other['run_id']}（--resume で再開できます）", 5)

    def ledger_line(self, result_text):
        if self.no_trace:
            # 時刻・フロー名・成否だけ。引数・理由・費用の欄にも中身を書かない
            outcome = "完了" if result_text == "完了" else "停止"
            row = (f"| {self.state['started_at']} | {self.run_id} | {md_cell(self.defn['name'])} | （残さない実行） "
                   f"| {outcome} | - |")
            append_md_row(os.path.join(self.ledger, "flow_runs.md"), FLOW_RUNS_HEADER, row)
            return
        # 切る前に伏せる（切れたトークンは一致しないので伏せられない）
        result_text = self.clean_reason(result_text)
        args_summary = self.mask(", ".join(f"{k}={v}" for k, v in masked_inputs(self.defn, self.state["inputs"]).items()))[:80]
        row = (f"| {self.state['started_at']} | {self.run_id} | {md_cell(self.defn['name'])} | {md_cell(args_summary)} "
               f"| {md_cell(result_text)[:120]} | ${self.state['llm_cost_usd']:.2f} |")
        append_md_row(os.path.join(self.ledger, "flow_runs.md"), FLOW_RUNS_HEADER, row)

    def claude_call_row(self, step_id, call, exit_code, max_budget):
        """claude -p の起動1回ごとに、呼び出しの直後に1行。
        gate 待ち・途中終了でも、それまでの起動は1日の合算に入る。費用はその1回の分だけ（累計を書かない）。"""
        cost = call.get("total_cost_usd")
        cost_cell = f"${float(cost):.4f}" if cost is not None else f"不明（上限の ${max_budget:.2f} と数える）"
        note = (f"{call.get('subtype') or 'error'}・exit {exit_code}・session {call.get('session_id') or '不明'}"
                f"・model {call.get('actual_model') or '未確認'}・{call.get('duration_ms')} ms")
        row = (f"| {now_local().strftime('%Y-%m-%d %H:%M')} | {self.run_id} | flow-llm | {md_cell(self.defn['name'])}/{md_cell(step_id)} "
               f"| {md_cell(note)} | {cost_cell} |")
        append_md_row(os.path.join(self.ledger, "claude_p_runs.md"), CLAUDE_RUNS_HEADER, row)

    def run(self, gate_answer=None):
        if self.no_trace:
            return self._run(gate_answer)
        lock = FileLock(self.state_path() + ".lock", f"run {self.run_id}").acquire()
        try:
            # ロックを取る前に読んだ状態が、その間に別の再開で進んでいたら止まる
            if os.path.exists(self.state_path()) and "updated_at" in self.state:
                try:
                    with open(self.state_path(), encoding="utf-8") as f:
                        on_disk = json.load(f).get("updated_at")
                except (OSError, ValueError):
                    on_disk = None
                if on_disk != self.state["updated_at"]:
                    raise FlowError(f"run {self.run_id} の状態が読み込んだ後に変わりました。もう一度 --resume してください", 5)
            return self._run(gate_answer)
        finally:
            lock.release()

    def _run(self, gate_answer=None):
        self.save()
        try:
            for st in self.defn["steps"]:
                sid = st["id"]
                prev = self.state["steps"].get(sid)
                if prev and prev.get("status") in ("done", "skipped"):
                    continue
                self.exec_step(st, gate_answer)
                gate_answer = None
            if self.out_path:
                write_result(self, self.out_path)
            self.state["status"] = "completed"
            self.save()
            self.ledger_line("完了")
            return 0, "completed"
        except GateWaiting as g:
            if self.no_trace:
                # 再開できないので、承認待ちでは止まる（中身は残さない）
                self.state["status"] = "stopped"
                self.ledger_line("停止")
                return 4, f"stopped: {g.step_id}: 残さない実行では gate を後から答えられません（端末で回して、その場で答える）"
            self.state["status"] = "gate_waiting"
            self.state["gate_step"] = g.step_id
            self.gate = self.mask(g.gate)
            self.save()
            self.ledger_line(f"gate 承認待ち（step: {g.step_id}）")
            return 3, f"gate_waiting: {g.step_id}"
        except FlowError as e:
            self.state["status"] = "stopped"
            self.state["stopped_reason"] = self.clean_reason(e.reason)
            if isinstance(e, GateRejected):
                self.state["gate_rejected"] = e.step_id
            self.save()
            self.ledger_line(f"停止: {e.reason}")
            return e.code, f"stopped: {self.mask(e.reason)}"
        except KeyboardInterrupt:
            self.state["status"] = "stopped"
            self.state["stopped_reason"] = "中止（Ctrl-C）"
            self.save()
            self.ledger_line("停止: 中止（Ctrl-C）")
            return 4, "stopped: 中止（Ctrl-C）"
        except Exception as e:  # 想定外の例外でも running のまま残さず、台帳に理由を残す
            self.state["status"] = "stopped"
            self.state["stopped_reason"] = self.clean_reason(f"想定外のエラー: {e!r}")
            self.save()
            self.ledger_line(f"停止: 想定外のエラー: {e!r}")
            return 4, f"stopped: 想定外のエラー: {self.mask(repr(e))}"

    def exec_step(self, st, gate_answer=None):
        sid, typ = st["id"], st["type"]
        rec = self.state["steps"].setdefault(sid, {"status": "running"})
        if "when" in st and not eval_when(st["when"], self.ctx):
            rec.update({"status": "skipped"})
            self.save()
            return
        try:
            if typ == "script":
                out = self.exec_script(st)
            elif typ == "llm":
                out = self.exec_llm(st, rec)
            elif typ == "gate":
                out = self.exec_gate(st, gate_answer)
            elif typ == "call":
                out = self.exec_call(st, rec, gate_answer)
            else:
                raise FlowError(f"未知の type です: {typ}", 2)
        except FlowError as e:
            rec.update({"status": "failed", "error": e.reason})
            raise
        rec.pop("error", None)
        rec.update({"status": "done", "output": out})
        self.save()

    def exec_script(self, st):
        cmd = [str(x) for x in render(st["run"], self.ctx)]
        cwd = os.path.join(self.root, st.get("cwd", "."))
        timeout = int(st.get("timeout_sec", 300))
        # stdin はデータの受け渡し口（JSON）。llm の出力も渡せる。コマンドにはならない
        stdin = json.dumps(render(st["stdin"], self.ctx), ensure_ascii=False) if "stdin" in st else None
        # script step にはトークンを渡さない（受けるのは llm の起動と認証確認だけ）
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_OAUTH_TOKEN"}
        try:
            p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, input=stdin)
        except subprocess.TimeoutExpired:
            # 例外の文にはコマンド全体（差し替えた値を含む）が入るので使わない
            raise FlowError(f"{st['id']}: script が {timeout} 秒で時間切れになりました")
        except OSError as e:
            raise FlowError(f"{st['id']}: script を実行できません（{st['run'][0]}: {e.strerror}）")
        except UnicodeDecodeError:
            raise FlowError(f"{st['id']}: script の出力が UTF-8 ではありません")
        if p.returncode != 0:
            tail = self.mask(p.stderr or p.stdout or "").strip()[-300:]   # 空白を落とすのは伏せた後（先に落とすと一致しない）
            if st.get("on_error") == "continue":
                return {"returncode": p.returncode, "stdout": p.stdout, "stderr": p.stderr}
            raise FlowError(f"{st['id']}: script が終了コード {p.returncode} で失敗: {tail}")
        out_text = p.stdout or ""
        try:
            return json.loads(out_text)
        except ValueError:
            return {"stdout": out_text}

    def llm_call_record(self, step_id, attempt, resp, max_budget):
        """1回の呼び出しの実測。"""
        model_usage = resp.get("modelUsage") if isinstance(resp.get("modelUsage"), dict) else {}
        used = []
        for name, u in model_usage.items():
            if isinstance(u, dict) and sum(int(u.get(k) or 0) for k in (
                    "inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")) > 0:
                used.append(name)
        return {
            "step": step_id, "attempt": attempt + 1, "environment": "claude-code",
            "requested_model": "opus", "requested_effort": "low", "requested_max_budget_usd": round(max_budget, 2),
            "actual_models": used,
            "actual_model": used[0] if len(used) == 1 else None,
            "actual_model_status": "observed" if len(used) == 1 else ("multiple" if used else "unverified"),
            "session_id": resp.get("session_id"), "duration_ms": resp.get("duration_ms"), "num_turns": resp.get("num_turns"),
            "total_cost_usd": resp.get("total_cost_usd"), "usage": resp.get("usage"), "modelUsage": model_usage or None,
            "is_error": resp.get("is_error"), "subtype": resp.get("subtype"),
        }

    def exec_llm_ollama(self, st, rec):
        """手元の Ollama で1回（失敗なら retries の回数まで）。費用は無いので予算と claude_p_runs.md には数えない。"""
        if not os.environ.get(local_llm.INNER_ENV):
            raise FlowError(f"{st['id']}: ollama の llm は外へ出られない状態（local のフロー）でだけ回せます")
        prompt = str(render(st["prompt"], self.ctx))
        retries = min(int(st.get("retries", 1)), 1)
        last_err = ""
        try:
            local_llm.check_model(st["model"])
        except local_llm.LocalError as e:
            raise FlowError(f"{st['id']}: {e.reason}")
        for attempt in range(retries + 1):
            try:
                content, meta = local_llm.chat(st["model"], prompt, st["output_schema"], st.get("options"),
                                               int(st.get("timeout_sec", 900)))
            except local_llm.LocalError as e:
                raise FlowError(f"{st['id']}: {e.reason}")
            self.state.setdefault("llm_calls", []).append(dict(meta, step=st["id"], attempt=attempt + 1,
                                                               environment="ollama-local", requested_model=st["model"]))
            if meta.get("truncated_risk"):
                raise FlowError(f"{st['id']}: 入力が num_ctx に収まりません（options.num_ctx を上げるか入力を分ける）")
            try:
                output = json.loads(content)
            except ValueError:
                output = None
                last_err = "出力が JSON ではありません"
            if output is not None:
                errs = validate_schema(output, st["output_schema"])
                if not errs:
                    return output
                last_err = "; ".join(errs)
            if attempt == retries:
                raise FlowError(f"{st['id']}: llm 出力のスキーマ検証に失敗: {last_err}")
        raise FlowError(f"{st['id']}: llm の実行に失敗しました")

    def exec_llm(self, st, rec):
        if st.get("provider", "claude") == "ollama":
            return self.exec_llm_ollama(st, rec)
        prompt = str(render(st["prompt"], self.ctx))
        retries = min(int(st.get("retries", 1)), 1)
        last_err = ""
        for attempt in range(retries + 1):
            remaining = self.run_budget - self.state["llm_cost_usd"]
            if remaining < 0.01:
                raise FlowError(f"{st['id']}: 1 run の llm コスト上限 ${self.run_limit:g} に達しています（費用の分からない失敗は、その回の上限額と数えます。続けるなら新しく実行してください）")
            max_budget = min(self.run_limit, remaining)
            cmd = build_llm_command(self.root, prompt, st.get("tools", "none"), max_budget)
            if not self._auth_checked:
                check_llm_auth(self.root)
                self._auth_checked = True
            try:
                p = subprocess.run(cmd, cwd=self.root, capture_output=True, text=True, timeout=LLM_TIMEOUT_SEC)
            except (OSError, UnicodeDecodeError, subprocess.TimeoutExpired, KeyboardInterrupt) as e:
                # 使った額が分からないので、この回の上限額を使ったと数える
                self.state["llm_cost_usd"] += max_budget
                self.claude_call_row(st["id"], {"subtype": "launch_error"}, "-", max_budget)
                if isinstance(e, KeyboardInterrupt):
                    raise
                # 例外の文には命令文が入りうるので使わない
                why = (f"{LLM_TIMEOUT_SEC} 秒で時間切れ" if isinstance(e, subprocess.TimeoutExpired)
                       else "応答が UTF-8 ではない" if isinstance(e, UnicodeDecodeError) else e.strerror)
                raise FlowError(f"{st['id']}: llm を実行できません（{why}）")
            try:
                resp = json.loads(p.stdout)
            except ValueError:
                resp = None
            call = self.llm_call_record(st["id"], attempt, resp if isinstance(resp, dict) else {}, max_budget)
            self.state.setdefault("llm_calls", []).append(call)
            cost = call.get("total_cost_usd")
            self.state["llm_cost_usd"] += max_budget if cost is None else float(cost)
            if call["modelUsage"] is not None:
                rec["modelUsage"] = call["modelUsage"]
            if call["usage"] is not None:
                rec["usage"] = call["usage"]
            self.save()
            self.claude_call_row(st["id"], call, p.returncode, max_budget)
            if p.returncode != 0:
                raise FlowError(f"{st['id']}: llm が終了コード {p.returncode} で失敗: {self.mask((p.stderr or '') or (p.stdout or ''))[-200:]}")
            if not isinstance(resp, dict):
                raise FlowError(f"{st['id']}: llm の応答が JSON ではありません")
            if self.state["llm_cost_usd"] > self.run_budget:
                raise FlowError(f"{st['id']}: 1 run の llm コスト上限 ${self.run_limit:g} を超えました")
            result = resp.get("result")
            try:
                output = json.loads(result) if isinstance(result, str) else result
            except ValueError:
                output = None
                last_err = "出力が JSON ではありません"
            if output is not None:
                errs = validate_schema(output, st["output_schema"])
                if not errs:
                    return output
                last_err = "; ".join(errs)
            if attempt == retries:
                raise FlowError(f"{st['id']}: llm 出力のスキーマ検証に失敗: {last_err}")
        raise FlowError(f"{st['id']}: llm の実行に失敗しました")

    def exec_gate(self, st, gate_answer=None):
        sid = st["id"]
        options = st.get("options") or ["承認", "却下"]
        rec = self.state["steps"].setdefault(sid, {"status": "running"})
        answer = gate_answer or rec.get("gate_answer")
        reject = st.get("reject")
        if reject is None:
            reject = ["却下"]
        if answer is None:
            # 参照を差し替えた文を見せ、何を見て決めたかを状態ファイルに残す
            # 伏せてから文字を外す（先に外すと、その文字を含む秘密が一致しない）
            prompt = gate_text(self.mask(render(sid if st.get("prompt") is None else st["prompt"], self.ctx)))
            rec["gate_prompt"] = prompt
            waiting = GateWaiting(sid, {"step": sid, "prompt": prompt, "options": options, "reject": reject})
            if self.non_interactive:
                raise waiting
            print(f"[gate] {self.mask(prompt)}")
            for i, o in enumerate(options):
                print(f"  {i + 1}. {o}")
            try:
                raw = input("番号を入力してください: ").strip()
            except EOFError:
                raise waiting  # 入力が閉じていたら承認待ちで止める
            try:
                answer = options[int(raw) - 1]
            except (ValueError, IndexError):
                raise FlowError(f"{sid}: gate の回答が不正です")
        if answer not in options:
            raise FlowError(f"{sid}: gate の回答が選択肢にありません: {answer}")
        if answer in reject:
            raise GateRejected(f"{sid}: gate で却下されました（{answer}）", sid)
        return {"choice": answer}

    def exec_call(self, st, rec, gate_answer=None):
        """子フローの run を call step に結びつけ、再開のときは同じ子の run を続ける。
        子が使える llm 予算は、親の 1 run の残り。gate の答えは子の最初の未完了 step に渡す。"""
        sub_defn = load_flow(self.root, st["flow"])
        sub_inputs = check_inputs(sub_defn, render(st.get("with") or {}, self.ctx))
        child_state = None
        child_id = rec.get("child_run_id")
        if child_id and not self.no_trace:
            cpath = os.path.join(self.state_dir, f"{child_id}.json")
            if os.path.exists(cpath):
                with open(cpath, encoding="utf-8") as f:
                    child_state = json.load(f)
        if child_state and child_state.get("gate_rejected"):
            raise GateRejected(f"{st['id']}: 呼び先フローの gate で却下されています（{child_state['gate_rejected']}）", st["id"])
        sub = Runner(self.root, sub_defn, sub_inputs, None, self.non_interactive, state=child_state, ledger=self.ledger,
                     secrets=self.secret_values(), run_limit=self.run_limit)
        if child_state is not None:
            sub.state["status"] = "running"
            sub.set_inputs(sub_inputs)  # 状態ファイルでは秘密が伏せてあるので、親から渡し直す
        sub.state["parent_run"] = self.run_id
        counted = float(rec.get("child_cost_counted") or 0.0)
        sub.run_budget = self.run_budget - (self.state["llm_cost_usd"] - counted)
        rec["child_run_id"] = sub.run_id
        # 答えは、この call step に置かれたもの（最上段の再開）か、親の call から渡されたもの（2段目以降）
        stored = rec.pop("gate_answer", None)
        answer = gate_answer or stored
        self.save()
        code, status = sub.run(gate_answer=answer)
        delta = sub.state["llm_cost_usd"] - counted
        self.state["llm_cost_usd"] += delta
        rec["child_cost_counted"] = sub.state["llm_cost_usd"]
        self.save()
        if code == 3:
            raise GateWaiting(st["id"], sub.gate)
        if code != 0:
            if sub.state.get("gate_rejected"):
                raise GateRejected(f"{st['id']}: 呼び先フローの gate で却下されました: {status}", st["id"])
            if sub.no_trace:
                raise FlowError(f"{st['id']}: 呼び先フローが停止しました（残さない実行）")
            raise FlowError(f"{st['id']}: 呼び先フローが停止しました: {status}")
        return {"run_id": sub.run_id, "status": status}


# ---------- CLI ----------

def find_root(arg_root):
    if arg_root:
        return os.path.abspath(arg_root)
    if os.environ.get("AIPLC_ROOT"):
        return os.path.abspath(os.environ["AIPLC_ROOT"])
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def check_inputs(defn, raw_inputs):
    declared = defn.get("inputs") or {}
    inputs = {}
    for k, spec in declared.items():
        if k in raw_inputs:
            v = raw_inputs[k]
            t = (spec or {}).get("type")
            if t == "number":
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    raise FlowError(f"inputs.{k} は number で指定してください", 2)
            elif t == "boolean" and isinstance(v, str):
                v = v.lower() in ("true", "1", "yes")
            inputs[k] = v
        elif (spec or {}).get("required"):
            raise FlowError(f"必須の inputs がありません: {k}", 2)
    for k in raw_inputs:
        if k not in declared:
            raise FlowError(f"宣言されていない inputs です: {k}", 2)
    return inputs


def main(argv=None):
    ap = argparse.ArgumentParser(prog="plc-flow runner")
    ap.add_argument("--root", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    pv = sub.add_parser("validate")
    pv.add_argument("flow")
    pr = sub.add_parser("run")
    pr.add_argument("flow")
    pr.add_argument("--input", action="append", default=[])
    pr.add_argument("--input-file", action="append", default=[])
    pr.add_argument("--layer", default=None)
    pr.add_argument("--non-interactive", action="store_true")
    pr.add_argument("--resume", default=None)
    pr.add_argument("--gate-answer", default=None)
    pr.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    root = find_root(args.root)

    if args.cmd == "list":
        for path in sorted(glob.glob(os.path.join(flows_dir(root), "*.flow.yaml"))):
            try:
                d = load_flow(root, os.path.basename(path)[:-len(".flow.yaml")])
                print(f"{d.get('name')}\t{d.get('description', '')}")
            except FlowError as e:
                print(f"{os.path.basename(path)}\t（読み込みエラー: {e.reason}）")
        return 0

    try:
        defn = load_flow(root, args.flow)
        validate_flow(root, defn)
        if args.cmd == "validate":
            print(json.dumps({"flow": defn["name"], "valid": True}, ensure_ascii=False))
            return 0
        non_interactive = args.non_interactive or bool(os.environ.get("PLC_FLOW_NONINTERACTIVE")) or not sys.stdin.isatty()
        raw = {}
        for n, item in enumerate(args.input, 1):
            if "=" not in item:   # 秘密の値かもしれないので、書かれた文は出さない
                raise FlowError(f"--input は k=v の形で指定してください（{n} 個目の --input）", 2)
            k, v = item.split("=", 1)
            raw[k] = v
        # 中身をシェルの履歴や ps に出さないため、値をファイルから読む
        for item in args.input_file:
            if "=" not in item:
                raise FlowError(f"--input-file は k=<ファイルのパス> の形で指定してください: {item}", 2)
            k, path = item.split("=", 1)
            try:
                with open(path, encoding="utf-8") as f:
                    raw[k] = f.read().rstrip("\n")
            except OSError as e:
                raise FlowError(f"--input-file の {k} を読めません（{e.strerror}）", 2)
        no_trace = defn.get("no_trace") is True
        # 残さない実行は claude を使わず、予算に数えない（local と必ず組）
        limits = (BUDGET_PER_RUN_USD, BUDGET_PER_DAY_USD) if no_trace else configured_budget(root)
        out_path = None
        if args.cmd == "run" and no_trace:
            if args.resume:
                raise FlowError("残さない実行（no_trace）の run は再開できません。始めからもう一度回してください", 2)
            out_path = check_out_path(root, args.out) if defn.get("result") else None
            if defn.get("result") and out_path is None:
                raise FlowError("このフローは --out（リポジトリの外の新しいファイル）が要ります", 2)
        elif args.out:
            raise FlowError("--out は no_trace: true で result のあるフローで使います", 2)
        if defn.get("local") is True and not os.environ.get(local_llm.INNER_ENV):
            return run_local_outer(root, defn, argv if argv is not None else sys.argv[1:])
        if os.environ.get(local_llm.INNER_ENV) and not local_llm.inside_client_sandbox():
            raise FlowError("外へ出られない状態（sandbox）の外で local の実行の印が付いています。runner.py run から回してください", 2)
        if args.resume:
            layer_for_state = ledger_dir(root, args.layer, defn)
            spath = os.path.join(layer_for_state, "flow_runs", f"{args.resume}.json")
            if not os.path.exists(spath):
                raise FlowError(f"再開する run の状態が見つかりません: {args.resume}", 2)
            try:
                with open(spath, encoding="utf-8") as f:
                    state = json.load(f)
            except (OSError, ValueError):
                state = None
            if not isinstance(state, dict) or not isinstance(state.get("steps"), dict) or not isinstance(state.get("inputs"), dict):
                raise FlowError(f"再開する run の状態を読めません: {args.resume}", 2)
            if state.get("flow") != defn["name"]:
                raise FlowError("再開する run とフローが一致しません", 2)
            if state.get("status") not in ("gate_waiting", "stopped", "running"):
                raise FlowError(f"再開できる状態ではありません: {state.get('status')}", 2)
            if state.get("gate_rejected"):
                raise FlowError(f"gate で却下された run は再開できません（{state['gate_rejected']}）", 2)
            # 秘密の inputs は状態ファイルに残していないので、再開のときに --input で渡し直す
            inputs = dict(state["inputs"])
            for k in secret_keys(defn):
                if k in raw:
                    inputs[k] = raw[k]
                elif inputs.get(k) == SECRET_MASK:
                    raise FlowError(f"秘密の inputs.{k} は再開のときに --input {k}=... で渡し直してください", 2)
            reason = budget_block_reason(root, defn, limits, float(state.get("llm_cost_usd") or 0))
            if reason:
                print(json.dumps({"flow": defn["name"], "status": "stopped", "reason": scrub_secret(reason)}, ensure_ascii=False))
                return 4
            state["status"] = "running"
            gate_step = state.get("gate_step")
            if gate_step and args.gate_answer:
                state["steps"].setdefault(gate_step, {"status": "running"})["gate_answer"] = args.gate_answer
            runner = Runner(root, defn, inputs, args.layer, non_interactive, state=state, run_limit=limits[0])
            runner.set_inputs(inputs)
            code, status = runner.run(gate_answer=None)
        else:
            inputs = check_inputs(defn, raw)
            reason = None if no_trace else budget_block_reason(root, defn, limits)
            if reason:
                print(json.dumps({"flow": defn["name"], "status": "stopped", "reason": scrub_secret(reason)}, ensure_ascii=False))
                return 4
            runner = Runner(root, defn, inputs, args.layer, non_interactive, run_limit=limits[0])
            if no_trace:
                runner.out_path = out_path
                code, status = runner.run()
                # 停止の理由には中身が入りうる。結果の JSON（AI の会話に渡ることがある）には決まった文だけを出し、
                # 詳しい理由は人が見ている端末の stderr にだけ出す
                if code != 0 and sys.stderr.isatty():
                    print(f"[詳細・端末だけ] {status}", file=sys.stderr)
                emit({"run_id": runner.run_id, "flow": defn["name"],
                      "status": "completed" if code == 0 else "stopped（詳しい理由は端末だけに出します）",
                      "out": out_path if code == 0 and out_path else None, "ledger": runner.ledger})
                return code
            # 同じフロー・同じ引数を同時に始めたときに、両方が通らないようにする
            start_lock = FileLock(os.path.join(runner.state_dir, f".start-{runner.state['inputs_hash']}.lock"),
                                  f"同じフロー・同じ引数の開始（{defn['name']}）").acquire()
            try:
                runner.check_conflict()
                runner.save()
            finally:
                start_lock.release()
            code, status = runner.run()
        result = {"run_id": runner.run_id, "flow": defn["name"], "status": status, "llm_cost_usd": runner.state["llm_cost_usd"], "ledger": runner.ledger}
        if code == 3:
            result["gate"] = runner.gate   # 承認する人に見せる問い（参照を差し替えた文）と選択肢
        emit(result)
        return code
    except FlowError as e:
        emit({"status": "error", "reason": e.reason})
        return e.code


def _ancestor_ids(path):
    """path とその上のフォルダの (st_dev, st_ino)。大文字・小文字の違いやリンクに左右されずに比べる。"""
    ids, cur = set(), path
    while True:
        try:
            st = os.stat(cur)
            ids.add((st.st_dev, st.st_ino))
        except OSError:
            pass
        nxt = os.path.dirname(cur)
        if nxt == cur:
            return ids
        cur = nxt


def _dir_id(path):
    try:
        st = os.stat(path)
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def check_out_path(root, out):
    """--out は絶対パスで、リポジトリ（Flow を含む）の外・同期されうるフォルダの外・親フォルダが在る・まだ無いファイル（上書きしない）。"""
    if not out:
        return None
    if not os.path.isabs(out):
        raise FlowError("--out は絶対パスで書いてください", 2)
    parent = os.path.dirname(out)
    if not os.path.isdir(parent):
        raise FlowError("--out の親フォルダがありません", 2)
    parent = os.path.realpath(parent)   # リンクの先の場所で確かめる
    up = _ancestor_ids(parent)
    for b in (root, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")):
        if _dir_id(b) in up:
            raise FlowError("--out がリポジトリ（Flow を含む）の中です。残さない実行の出力はリポジトリの外に置いてください", 2)
    home = os.path.expanduser("~")
    synced = [os.path.join(home, "Library", "CloudStorage"), os.path.join(home, "Library", "Mobile Documents"),
              os.path.join(home, "Dropbox"), os.path.join(home, "Desktop"), os.path.join(home, "Documents")]
    if os.path.isdir(home):
        synced += [os.path.join(home, n) for n in os.listdir(home) if n.lower().startswith(("onedrive", "google drive", "box"))]
    for b in synced:
        if _dir_id(b) in up:
            raise FlowError("--out が同期されうるフォルダ（iCloud・OneDrive・Dropbox など）の中です。同期しないフォルダに置いてください", 2)
    full = os.path.join(parent, os.path.basename(out))
    if os.path.lexists(full):
        raise FlowError("--out のファイルがすでにあります（上書きしません）", 2)
    return full


def write_result(runner, out_path):
    """result に書いた step の出力の項目を --out に書く（文字列はそのまま、それ以外は JSON）。台帳の「完了」より前に書く。"""
    spec = runner.defn["result"]
    value = ((runner.state["steps"].get(spec["step"]) or {}).get("output") or {}).get(spec["field"])
    if value is None:
        raise FlowError("result の値がありません（step が飛ばされたか、出力に項目がありません）")
    text = scrub_secret(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1))
    try:
        fd = os.open(out_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        raise FlowError(f"--out に書けません（{e.strerror}）")


def emit(result):
    """結果の JSON。local の内側では、外側が読むファイルに書く（gate の表示と混ざらないように）。
    トークンの値が混ざっていたら伏せる。"""
    result = json.loads(scrub_secret(json.dumps(result, ensure_ascii=False)))
    path = os.environ.get("PLC_FLOW_RESULT_FILE") if os.environ.get(local_llm.INNER_ENV) else None
    if path:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False)
    else:
        print(json.dumps(result, ensure_ascii=False))


def run_local_outer(root, defn, argv):
    """local: true のフロー。Ollama を sandbox の中で起動し、runner を道具の側の sandbox の中で回し、終わりを確かめる。"""
    # local のフローは claude を使わない。外側の道具（lsof・ps など）にもトークンを持たせない
    os.environ.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    session = local_llm.LocalSession()
    result = None
    code = 4
    try:
        session.start()
        result_file = os.path.join(session.tmp, "result.json")
        os.environ["PLC_FLOW_RESULT_FILE"] = result_file
        try:
            rest, skip = [], False
            for a in argv:
                if skip:
                    skip = False
                elif a == "--root":
                    skip = True
                elif not a.startswith("--root="):
                    rest.append(a)
            code, _ = local_llm.run_inner(["--root", root] + rest, session)
        finally:
            os.environ.pop("PLC_FLOW_RESULT_FILE", None)
        try:
            with open(result_file, encoding="utf-8") as f:
                result = json.load(f)
        except (OSError, ValueError):
            result = {"status": "error", "reason": f"内側の runner が結果を返しませんでした（終了コード {code}）"}
            code = code or 4
    except (local_llm.LocalError, OSError) as e:
        result = {"flow": defn["name"], "status": "error", "reason": getattr(e, "reason", None) or f"Ollama を起動する準備ができません: {e}"}
        code = 4
    finally:
        fails = session.close()
    result = dict(result or {})
    result["local_checks"] = session.checks
    if fails:
        result["local_check_failures"] = fails
        result["status"] = f"stopped: 終わりの確認で NG: {'; '.join(fails)}"
        if result.get("out"):
            result["out_note"] = "--out は終わりの確認が通らなかった実行の出力です。使う前に、NG の中身を確かめてください"
        if result.get("ledger") and result.get("run_id"):
            row = (f"| {now_local().strftime('%Y-%m-%d %H:%M')} | {result['run_id']} | {md_cell(defn['name'])} | （残さない実行） "
                   f"| 停止（終わりの確認で NG） | - |")
            append_md_row(os.path.join(result["ledger"], "flow_runs.md"), FLOW_RUNS_HEADER, row)
        code = 4
    print(scrub_secret(json.dumps(result, ensure_ascii=False)))
    return code


if __name__ == "__main__":
    sys.exit(main())
