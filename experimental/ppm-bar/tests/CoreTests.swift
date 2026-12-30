// Core.swift のテスト。架空の JSON と、一時フォルダの偽の ppm_state.py だけを使う。
//   CoreTests <python3>                     合成のデータの確認
//   CoreTests <python3> --load <root> <full|work>   root の ppm_state.py を実際に読み、要点を1行で出す
import Foundation

@main enum CoreTests {
    static var count = 0
    static func check(_ condition: @autoclosure () -> Bool, _ message: String) {
        count += 1
        if !condition() { print("FAIL: \(message)"); exit(1) }
    }
    static func message(_ result: Result<PortfolioState, LoadError>) -> String {
        if case .failure(let e) = result { return e.message }
        return ""
    }

    static let sample = """
    {"format": 1, "date": "2026-01-20", "generated_at": "2026-01-20T09:00:00+09:00", "scope": "full", "new_field": [1],
     "in_progress": [
      {"id": "A-1", "title": "受付の手順書", "group": "work", "subgroup": "主軸", "status": "blocked", "deadline": "2026-01-19", "waiting": 1, "ready_tasks": 2},
      {"id": null, "title": "本棚の整理", "group": "private", "subgroup": null, "status": null, "deadline": null, "waiting": 0, "ready_tasks": 0},
      {"id": "A-2", "title": "名札づくり", "group": "work", "subgroup": "支援課題", "status": "active", "deadline": "2026-01-20", "waiting": 0, "ready_tasks": null},
      {"id": "A-3", "title": "社内アンケート", "group": "work", "subgroup": "主軸", "status": "active", "deadline": null, "waiting": 0, "ready_tasks": 0}],
     "waiting": [{"id": "A-1", "title": "受付の手順書", "question": "目次はこの順でよいか", "since": "1/20 08:50"}],
     "today": {"state": "ok", "done": 1, "left": 1, "moved": 1, "daily_done": 1, "daily_left": 2, "items": [
      {"title": "目次を書く", "first": true, "done": true, "moved": null},
      {"title": "名札の紙を選ぶ", "first": false, "done": false, "moved": null},
      {"title": "設問を直す", "first": false, "done": false, "moved": "繰り越し"}]},
     "hidden": {"in_progress": 0, "waiting": 0}, "problems": []}
    """
    static func state(_ edits: [(String, String)] = []) -> PortfolioState {
        var text = sample
        for (a, b) in edits { precondition(text.contains(a)); text = text.replacingOccurrences(of: a, with: b) }
        return try! Reader.decode(Data(text.utf8)).get()
    }

    static func main() throws {
        let args = CommandLine.arguments
        guard args.count > 1 else { print("usage: CoreTests <python3> [--load <root> <full|work>]"); exit(2) }
        if args.count == 5, args[2] == "--load" {
            switch Reader(source: Source(root: URL(fileURLWithPath: args[3]), python: args[1], full: args[4] == "full")).load() {
            case .success(let s): print("\(s.scope) | \(s.date) | \(s.summary) | 題名 \(s.in_progress.count) | 行 \(s.today.items?.count ?? -1)")
            case .failure(let e): print(e.message); exit(1)
            }
            return
        }

        var s = state()
        check(s.barTitle == " P 1", "bar shows the number of waiting questions")
        check(s.summary == "進行中 4 · 答え待ち 1 · 今日の計画 1/3", "summary counts")
        check(s.progress == "完了 1 / 3 · 33%（繰り越しなど 1）", "moved rows stay in the denominator")
        check(s.daily == "毎日の決まった作業 1 / 3", "daily work is counted apart")
        check(s.groups.map(\.name) == ["仕事 · 主軸", "仕事 · 支援課題", "私生活"], "work first, private last")
        check(s.groups[0].projects.map(\.title) == ["受付の手順書", "社内アンケート"], "order inside a group is kept")
        check(s.in_progress[0].note(today: s.date) == "止まっている · 期限 2026-01-19（過ぎています） · 答え待ち 1 · 始める時期の来たタスク 2", "note of a project")
        check(s.in_progress[2].note(today: s.date) == "期限 2026-01-20", "a deadline today is not overdue")
        check(s.in_progress[3].note(today: s.date).isEmpty, "no note when nothing to say")

        s = state([("\"hidden\": {\"in_progress\": 0, \"waiting\": 0}", "\"hidden\": {\"in_progress\": 3, \"waiting\": 2}")])
        check(s.projectCount == 7 && s.barTitle == " P 3", "hidden ones are counted")
        let plan = String(sample[sample.range(of: "\"today\": {")!.lowerBound..<sample.range(of: "\"hidden\"")!.lowerBound])
        s = state([(plan, "\"today\": {\"state\": \"missing\"}, ")])
        check(s.planTotal == nil && s.progress.contains("まだありません") && !s.progress.contains("%"), "no percentage without a plan")
        check(s.summary.hasSuffix("今日の計画 なし") && s.daily == nil, "missing plan in the summary")
        s = state([(plan, "\"today\": {\"state\": \"unreadable\"}, ")])
        check(s.progress.contains("読めません") && s.summary.hasSuffix("読めない"), "unreadable plan is said so")
        s = state([(plan, "\"today\": {\"state\": \"ok\", \"done\": 0, \"left\": 0, \"moved\": 0, \"daily_done\": 0, \"daily_left\": 0}, ")])
        check(s.progress == "今日の計画に行がありません。" && s.today.items == nil, "empty plan does not divide by zero")

        check(message(Reader.decode(Data("[HOLD]".utf8))).contains("JSON を読めません"), "broken JSON")
        check(message(Reader.decode(Data("{\"format\": 2}".utf8))).contains("番号が 2"), "another format number")
        check(message(Reader.decode(Data("{\"format\": 1}".utf8))).contains("欄が足りない"), "missing fields")

        check(message(Source.from { _ in nil }.flatMap { Reader(source: $0).load() }).contains("--repo"), "no default repository")
        let values = ["PPMRoot": "/tmp/project", "PPMPython": "/usr/bin/python3", "PPMScope": "work"]
        check((try? Source.from { values[$0] }.get())?.full == false, "scope work")
        check((try? Source.from { $0 == "PPMScope" ? "full" : values[$0] }.get())?.full == true, "scope full")

        let root = FileManager.default.temporaryDirectory.appendingPathComponent("ppm-bar-test 名前 " + UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let script = root.appendingPathComponent(".claude/skills/ppm/ppm_state.py")
        try FileManager.default.createDirectory(at: script.deletingLastPathComponent(), withIntermediateDirectories: true)
        let reader = Reader(source: Source(root: root, python: args[1], full: true), timeout: 30)
        check(message(reader.load()).contains("見つかりません"), "script is missing")
        func fake(_ body: String) throws { try body.write(to: script, atomically: true, encoding: .utf8) }
        try fake("import json, sys\nd = json.loads('''\(sample)''')\nd['problems'] = [sys.argv[1], sys.argv[2], sys.argv[3], 'x' * 300000]\nprint(json.dumps(d, ensure_ascii=False))\n")
        let loaded = try reader.load().get()
        check(loaded.problems[0] == "--root" && loaded.problems[1] == root.path && loaded.problems[2] == "--full", "arguments, with spaces and Japanese in the path")
        check(loaded.problems[3].count == 300000, "large output does not block")
        try fake("import sys\nprint('warning', file=sys.stderr)\nprint('[HOLD] 設定が壊れている', file=sys.stderr)\nsys.exit(2)\n")
        check(message(reader.load()).contains("[HOLD] 設定が壊れている"), "reason of a failure is shown")
        try fake("import time\ntime.sleep(30)\n")
        let begun = Date()
        check(message(Reader(source: reader.source, timeout: 1).load()).contains("1秒たっても"), "timeout")
        check(Date().timeIntervalSince(begun) < 10, "timeout does not wait for the script")
        check(message(Reader(source: Source(root: root, python: "/nonexistent/python3", full: true)).load()).contains("起動できません"), "python is missing")
        print("PASS: \(count) checks")
    }
}
