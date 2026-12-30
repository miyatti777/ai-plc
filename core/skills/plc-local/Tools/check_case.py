#!/usr/bin/env python3
"""case.yaml の形と、状態と確認結果の食い違いを調べる（読むだけ）。
使い方: python3 check_case.py <cases/案件ID のフォルダ>...
終了コード: 0=問題なし / 1=問題あり
見つけられないもの: 式で書かれていない計算の誤り（表の合計など）、資料に無い記述、根拠の文の誤り"""
import re, sys
from pathlib import Path
try:
    import yaml
except ImportError:  # Mac 付属の Python には PyYAML が無いので、同梱のものを使う
    sys.path.append(str(Path(__file__).resolve().parent / "vendor"))
    import yaml

STATUS = {"pending", "in_progress", "completed", "blocked"}
RESULT = {"ok", "ng", "unknown"}
TOP = {"case_id", "name", "goal", "done_when", "tasks", "case_check", "log"}
TASK = {"id", "name", "depends_on", "status", "output", "done_when", "check", "note"}
LAST = "資料に無い事実や数字が書かれていない"
EMPTY_WORDS = {"", "確認した", "確認しました", "確認済み", "確認済", "問題なし", "ok"}


class Loader(yaml.SafeLoader):
    """同じ項目が2回書かれていたらエラーにする"""

    def construct_mapping(self, node, deep=False):
        keys = [k.value for k, _ in node.value]
        if len(keys) != len(set(keys)):
            raise yaml.YAMLError("同じ項目が2回書かれている")
        return super().construct_mapping(node, deep)


def sums(text):
    """「a＋b＝c」の形の足し算・引き算を計算し直し、合わないものを返す"""
    t = text.translate(str.maketrans("０１２３４５６７８９＋－−＝，．", "0123456789+--=,."))
    t = re.sub(r"(?m)^\s*(?:[-*]|\d+\.)\s+", "", t).replace("**", "")  # 箇条書きの記号と太字を外す
    n = r"(?:[^\d+\-=、。「」|]{0,12})(\d[\d,]*)\s*(?:円|人|台|枚|件|個)?"
    bad = []
    for m in re.finditer(rf"{n}(?:\s*[+\-]\s*{n})+\s*=\s*{n}", t):
        s = m.group(0)
        # 掛け算・小数・千や万・日付・負の数で始まる式は対象にしない
        around = t[max(0, m.start() - 2):m.start()] + s + t[m.end():m.end() + 2]
        if re.search(r"[×*/÷千万]|\d\.\d|\d{4}-\d{1,2}-\d", around) or (s[0].isdigit() and t[:m.start()].endswith(("-", "+"))):
            continue
        left, right = s.rsplit("=", 1)
        parts = re.findall(r"([+\-]?)[^\d+\-]*(\d[\d,]*)", left)
        total = sum((-1 if x == "-" else 1) * int(v.replace(",", "")) for x, v in parts)
        if total != int(re.search(r"\d[\d,]*", right).group(0).replace(",", "")):
            bad.append(f"計算が合わない: {s.strip()}（正しくは {total:,}）")
    return bad


def strs(v):
    return isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)


def check_results(label, done, chk):
    """確認の結果の形と根拠を調べる。戻り値: (指摘, 全部 ok か)"""
    if not isinstance(chk, list) or not all(isinstance(c, dict) for c in chk):
        return [f"{label}: 確認の結果の形が違う"], False
    out = []
    for c in chk:
        r, e = c.get("result"), c.get("evidence")
        if not isinstance(r, str) or r not in RESULT:
            out.append(f"{label}: 条件{c.get('n')} の結果の値が違う")
        if not isinstance(e, str) or e.strip(" 　。.").lower() in EMPTY_WORDS:
            out.append(f"{label}: 条件{c.get('n')} の根拠が無い")
        else:
            out += [f"{label}: 条件{c.get('n')} の根拠の{b}" for b in sums(e)]
    full = bool(done) and [c.get("n") for c in chk] == list(range(1, len(done) + 1))
    if chk and not full:
        out.append(f"{label}: 確認が条件の数だけ無い")
    return out, full and all(c.get("result") == "ok" for c in chk)


def check_task(folder, t, status):
    i = t.get("id")
    if set(t) != TASK:
        return [f"{i}: 項目が決まった形と違う"]
    if not isinstance(i, str) or not i.strip():
        return ["タスクの ID が無い"]
    if not isinstance(t["status"], str) or t["status"] not in STATUS:
        return [f"{i}: status の値が違う"]
    if not strs(t["done_when"]) or not strs(t["depends_on"]):
        return [f"{i}: done_when か depends_on の形が違う"]
    out, ok = check_results(i, t["done_when"], t["check"])
    for dep in t["depends_on"]:
        if dep == i:
            out.append(f"{i}: 自分自身に依存している")
        elif dep not in status:
            out.append(f"{i}: 依存先 {dep} が無い")
        elif t["status"] in ("in_progress", "completed") and status[dep] != "completed":
            out.append(f"{i}: 依存先 {dep} が終わっていない")
    if t["status"] in ("pending", "in_progress") and t["check"]:
        out.append(f"{i}: {t['status']} なのに、前の確認の結果が残っている")
    if t["status"] == "blocked" and (ok or not t["check"]):
        out.append(f"{i}: blocked なのに、足りない条件が記録されていない")
    if t["status"] == "completed":
        if not ok:
            out.append(f"{i}: completed なのに、全部の条件が ok になっていない")
        if not t["done_when"] or t["done_when"][-1].rstrip("。") != LAST:
            out.append(f"{i}: 最後の条件が「{LAST}」になっていない")
        base = (folder / "output").resolve()
        f = (folder / str(t["output"]).replace("\0", "")).resolve()
        if not f.is_relative_to(base):
            out.append(f"{i}: 成果物の場所が output/ の外になっている")
        elif not f.is_file():
            out.append(f"{i}: completed なのに、成果物が無い")
        else:
            body = f.read_text(encoding="utf-8", errors="replace")
            out += [f"{i}: 成果物の{b}" for b in sums(body)] if body.strip() else [f"{i}: 成果物が空"]
    return out


def check(folder):
    """戻り値: (指摘の一覧, 案件全体が完了しているか)"""
    folder = Path(folder)
    try:
        d = yaml.load((folder / "case.yaml").read_text(encoding="utf-8"), Loader)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, TypeError, ValueError) as e:
        return [f"case.yaml を読めない: {str(e).splitlines()[0]}"], False
    if not isinstance(d, dict) or set(d) != TOP:
        return ["case.yaml の項目が決まった形と違う"], False
    out = []
    if d["case_id"] != folder.name:
        out.append("case_id がフォルダ名と違う")
    if not isinstance(d["tasks"], list) or not all(isinstance(t, dict) for t in d["tasks"]):
        return out + ["tasks の形が違う"], False
    if not isinstance(d["log"], list):
        out.append("log の形が違う")
    ids = [str(t.get("id")) for t in d["tasks"]]
    if len(ids) != len(set(ids)):
        out.append("タスクの ID が重なっている")
    if d["tasks"] and (not isinstance(d["goal"], str) or not d["goal"].strip() or not d["done_when"] or not strs(d["done_when"])):
        out.append("案件の目的か完了条件が無い")
    status = {i: t.get("status") for i, t in zip(ids, d["tasks"])}
    for t in d["tasks"]:
        out += check_task(folder, t, status)
    more, ok = check_results("案件全体", d["done_when"], d["case_check"])
    all_done = bool(d["tasks"]) and all(s == "completed" for s in status.values())
    if ok and not all_done:
        more.append("案件全体: 終わっていないタスクがあるのに、完了条件が ok になっている")
    out += more
    return out, ok and all_done and not out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    rc = 0
    for a in sys.argv[1:]:
        try:
            r, done = check(a)
        except Exception as e:  # 1件の失敗で残りの点検を止めない
            r, done = [f"点検できない（{type(e).__name__}）"], False
        print(f"{Path(a).name}: " + ("問題なし" if not r else f"{len(r)}件") + ("／案件全体は完了" if done else "／案件全体は未完了"))
        for x in r:
            print("  - " + x)
        rc |= bool(r)
    sys.exit(rc)
