#!/usr/bin/python3
"""手元のLLM専用の Mac 利用者（localllm）の中を準備し、架空の案件で試す。本人が Mac 標準のターミナルで動かす。

  sudo /usr/bin/python3 -I <このファイルの絶対パス>
  sudo -k        （終わったら。sudo を使える状態を消してから、ターミナルを閉じる）

先に、.ai-plc/config.yaml の local_llm につなぎ先を書き（項目は settings.py の説明にある）、
「システム設定 → ユーザとグループ」で、利用者 localllm（種類は「通常」）を追加しておく。
すること:
  1. localllm のホームを、本人のほかは開けないようにする（chmod 700）
  2. OpenWork、接続用の合言葉と証明書（設定にあるときだけ）、手順書、道具を localllm のホームへ写す（合言葉は表示しない。OpenWork は署名を確認する）
  3. 受け渡し場所（Mac の共有フォルダの中の localllm）を作る（枠 to_llm はあなた、進捗 progress は localllm だけが書ける）
  4. 架空の案件を手元のLLMに進めさせ、進捗を出す（--no-test で省ける）
しないこと: 利用者の追加・削除、パスワードの扱い、いつもの AI の設定の変更、今のホームのファイルの変更・削除。
もう一度動かしてもよい。変えるのは手順書・設定・道具と架空の案件だけで、本物の案件と会話の記録は変えない。"""
import sys
if not sys.flags.isolated:  # ほかの部品を読み込む前に確認する
    sys.exit("止めた: /usr/bin/python3 に -I を付けて動かす（ほかの場所の部品を読まないため）")
import grp, json, os, pwd, signal, stat, subprocess, time

USER = "localllm"
HOME = os.path.join("/Users", USER)
SHARED = os.path.join("/Users", "Shared", USER)
HERE = os.path.dirname(os.path.realpath(__file__))
KIT = os.path.join(os.path.dirname(HERE), "Kit")
TEST = os.path.join(HERE, "selftest")
TEST_ID = "LOCAL-SELFTEST"
TOOLS = ("local_side.py", "progress_form.py", "check_case.py")
APP = "/Applications/OpenWork.app"  # 本人の利用者が書き換えられるので、localllm では写しだけを使う
COPY = "Applications/OpenWork.app"
SIGNER = "F5DJWB4CCV"  # OpenWork の配布元（Different AI）の署名の番号
MARK = "MEJIRUSHI-7731"  # 試験の資料（selftest/memo.md）にだけある語
CONF = ".config/local-llm/"  # localllm の中での、合言葉と証明書の置き場
OUT = """#!/bin/zsh -f
/usr/bin/python3 -I ~/.local/lib/localllm/run.py progress
read -r "?Enter で閉じる"
"""
RUN = """import os, sys
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
sys.dont_write_bytecode = True
import local_side
sys.exit(local_side.main())
"""


def stop(text):
    print("止めた:", text)
    sys.exit(1)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def as_me(me, cmd):
    """本人の権限で動かし、出たものを受け取る（設定と合言葉を root で読まない）"""
    q = subprocess.run(cmd, user=me.pw_uid, group=me.pw_gid, extra_groups=[], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                       env={"HOME": me.pw_dir, "PATH": "/usr/bin:/bin", "LANG": "ja_JP.UTF-8"})
    return q.stdout if q.returncode == 0 else None


def signed(app):
    """署名が正しく、配布元が合っているか"""
    q = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", f'-R=anchor apple generic and certificate leaf[subject.OU] = "{SIGNER}"', app],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return q.returncode == 0


def as_user(u, func):
    """func を localllm として動かす（root のまま localllm のホームに書かない）"""
    sys.stdout.flush()
    pid = os.fork()
    if pid == 0:
        rc = 1
        try:
            os.initgroups(u.pw_name, u.pw_gid)
            os.setgid(u.pw_gid)
            os.setuid(u.pw_uid)
            os.umask(0o077)
            os.chdir(u.pw_dir)
            rc = func() or 0
        except BaseException as e:
            print("止めた:", type(e).__name__, e)
        finally:
            sys.stdout.flush()
            os._exit(rc)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


def folder(path, uid, gid):
    """リンクや他人のフォルダを使わずに、受け渡し場所を作る"""
    if not os.path.lexists(path):
        os.mkdir(path, 0o755)
        os.chown(path, uid, gid)
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid:
        stop(f"{path} が、思っていたフォルダではない")
    os.chmod(path, 0o755)


def install(home, files):
    def put(rel, data, mode):
        path = os.path.join(home, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        if os.path.lexists(tmp):
            os.unlink(tmp)
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)

    def work():
        os.chmod(home, 0o700)
        os.makedirs(os.path.join(home, "LocalLLM", "cases"), exist_ok=True)
        os.makedirs(os.path.join(home, ".local", "tmp"), exist_ok=True)
        for rel, (data, mode) in files.items():
            put(rel, data, mode)
        app = os.path.join(home, COPY)
        if not os.path.lexists(app):
            os.makedirs(os.path.dirname(app), exist_ok=True)
            if os.path.lexists(app + ".tmp"):  # 前に途中で止まった写しは使わない
                os.rename(app + ".tmp", f"{app}.{int(time.time())}.old")
            if subprocess.run(["/usr/bin/ditto", APP, app + ".tmp"]).returncode or not signed(app + ".tmp"):
                print("OpenWork を写せないか、署名が正しくない")
                return 1
            os.rename(app + ".tmp", app)
        if not signed(app):
            print("localllm の OpenWork の署名が正しくない")
            return 1
    return work


def selftest(home, memo, hosts, ca):
    """架空の案件を、画面を使わずに手元のLLMで進める。会話の記録は localllm の中にだけ残す"""
    work = os.path.join(home, "LocalLLM")
    env = {"HOME": home, "PATH": "/usr/bin:/bin", "TMPDIR": os.path.join(home, ".local", "tmp"), "LANG": "ja_JP.UTF-8", "NODE_USE_ENV_PROXY": "1"}
    if ca:
        env["NODE_EXTRA_CA_CERTS"] = os.path.join(home, CONF + "ca.pem")
    for k, v in (("https_proxy", "http://127.0.0.1:9"), ("http_proxy", "http://127.0.0.1:9"), ("no_proxy", ",".join(hosts))):
        env[k] = env[k.upper()] = v
    case = os.path.join(work, "cases", TEST_ID)

    def side(cmd, log):  # 出力は localllm の中にだけ残す（この画面はいつもの AI が読めることがある）
        return subprocess.run(["/usr/bin/python3", "-I", os.path.join(home, ".local/lib/localllm/run.py"), cmd, "--only", TEST_ID], env=env, stdout=log, stderr=log).returncode

    def run():
        log = open(os.path.join(home, ".local", "selftest.log"), "ab")
        if os.path.isdir(case):  # 前の試験の結果で合格にしないように、よけてから始める
            os.rename(case, os.path.join(home, ".local", "tmp", f"{TEST_ID}-{int(time.time())}"))
        if side("sync", log):
            return 1
        with open(os.path.join(case, "input", "memo.md"), "wb") as f:
            f.write(memo)
        for text in (f"{TEST_ID} の T001 を進めて", f"{TEST_ID} の T001 を確認して"):
            t = time.time()
            p = subprocess.Popen([os.path.join(home, COPY, "Contents/Resources/sidecars/opencode2"), "run", "--standalone", "--auto", "--format", "json", text],
                                 cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
            try:
                rc = p.wait(timeout=400)
            except subprocess.TimeoutExpired:
                rc = "時間切れ"
            try:
                os.killpg(p.pid, signal.SIGKILL)  # 残った子の処理も止める
            except OSError:
                pass
            print(f"手元のLLM「{text}」: 終了 {rc}・{time.time() - t:.0f}秒", flush=True)
            if rc != 0:
                print("手元のLLMが動いていないときは、起動してから、もう一度このコマンドを動かす")
                return 1
        if side("progress", log):
            print("進捗を出せなかった")
            return 1
        with open(f"{SHARED}/progress/{TEST_ID}.json", "rb") as f:
            done = json.load(f)["tasks"]["T001"]["status"] == "completed"
        try:
            with open(os.path.join(case, "output", "T001.md"), "rb") as f:
                name = MARK.encode() in f.read()
        except OSError:
            name = False
        print(f"手元のLLMが完了にした: {'はい' if done else 'いいえ'} / 成果物に資料の合図の語がある: {'はい' if name else 'いいえ'}")
        return 0 if done and name else 1
    return run


def main():
    test = "--no-test" not in sys.argv[1:]
    if [a for a in sys.argv[1:] if a != "--no-test"]:
        stop("使える指定は --no-test だけ")
    if os.geteuid() != 0 or not os.environ.get("SUDO_UID", "").isdigit():
        stop("sudo を付けて動かす")
    me = pwd.getpwuid(int(os.environ["SUDO_UID"]))
    try:
        u = pwd.getpwnam(USER)
    except KeyError:
        stop(f"利用者 {USER} がまだ無い。「システム設定 → ユーザとグループ」で「通常」の利用者として追加する")
    if u.pw_uid < 501 or u.pw_uid == me.pw_uid or u.pw_dir != HOME:
        stop(f"利用者 {USER} の形が、思っていたものと違う")
    if grp.getgrnam("admin").gr_gid in os.getgrouplist(USER, u.pw_gid):
        stop(f"{USER} が管理者になっている。「通常」に変える")
    out = as_me(me, ["/usr/bin/python3", "-I", os.path.join(HERE, "settings.py"), "--setup", COPY, CONF])
    if not out:
        stop("手元のLLMの設定を読めない（上の理由を直す）")
    s = json.loads(out)
    if not s:
        stop("手元のLLMの設定がまだ無い。リポジトリの .ai-plc/config.yaml の local_llm に、base_url と model を書く（setup.md の手順1）")
    lib = ".local/lib/localllm/"
    files = {"LocalLLM/AGENTS.md": (read(KIT + "/AGENTS.md"), 0o600), "LocalLLM/opencode.jsonc": (s["opencode"].encode(), 0o600),
             "1_open.command": (s["open"].encode(), 0o700), "2_progress.command": (OUT.encode(), 0o700), lib + "run.py": (RUN.encode(), 0o600)}
    for key, name in (("api_key_file", "api_key"), ("ca_file", "ca.pem")):
        if s[key]:
            files[CONF + name] = (as_me(me, ["/bin/cat", s[key]]) or stop(f"{key} のファイルを読めないか、空: {s[key]}"), 0o600)
    for n in TOOLS:
        files[lib + n] = (read(os.path.join(HERE, n)), 0o600)
    for n in sorted(os.listdir(HERE + "/vendor/yaml")):
        if n.endswith(".py") or n == "LICENSE":
            files[lib + "yaml/" + n] = (read(HERE + "/vendor/yaml/" + n), 0o600)
    memo, frame = read(TEST + "/memo.md"), read(TEST + "/frame.json")
    if not os.path.isdir(u.pw_dir):
        subprocess.run(["/usr/sbin/createhomedir", "-c", "-u", USER], stdout=subprocess.DEVNULL)
    if not os.path.isdir(u.pw_dir) or os.path.islink(u.pw_dir) or os.stat(u.pw_dir).st_uid != u.pw_uid:
        stop(f"{u.pw_dir} が無いか、持ち主が違う。一度 {USER} でログインしてから、もう一度動かす")
    if " allow " in subprocess.run(["/bin/ls", "-led", u.pw_dir], stdout=subprocess.PIPE).stdout.decode():
        stop(f"{u.pw_dir} に、ほかの利用者を許す設定（ACL）が付いている")
    if not signed(APP):
        stop("OpenWork の署名が正しくない")
    if as_user(u, install(u.pw_dir, files)):
        stop("localllm のホームへ写せなかった")
    folder(SHARED, 0, 0)
    folder(SHARED + "/to_llm", me.pw_uid, me.pw_gid)
    folder(SHARED + "/progress", u.pw_uid, u.pw_gid)
    print("準備: できた", flush=True)
    if not test:
        return 0

    def put_frame():
        os.umask(0o022)
        with open(f"{SHARED}/to_llm/{TEST_ID}.json", "wb") as f:
            f.write(frame)
    if as_user(me, put_frame):
        stop("架空の案件を渡せなかった")
    rc = as_user(u, selftest(u.pw_dir, memo, s["hosts"], bool(s["ca_file"])))
    print("架空の案件での試験:", "できた" if rc == 0 else "できなかった（準備は済んでいる）")
    return rc


if __name__ == "__main__":
    sys.exit(main())
