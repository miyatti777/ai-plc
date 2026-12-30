// PPMBar の読む側。ppm_state.py を起動して、返ってきた JSON を画面の言葉にする。ファイルは書かない。
import Foundation

/// ppm_state.py の出力（format 1）。使う欄だけを読む。知らない欄は無視する
struct PortfolioState: Decodable, Equatable {
    static let format = 1

    struct Project: Decodable, Equatable {
        let id: String?
        let title: String
        let group: String
        let subgroup: String?
        let status: String?
        let deadline: String?
        let waiting: Int
        let ready_tasks: Int?
    }
    struct Question: Decodable, Equatable {
        let id: String?
        let title: String
        let question: String
        let since: String?
    }
    struct PlanItem: Decodable, Equatable {
        let title: String
        let first: Bool
        let done: Bool
        let moved: String?
    }
    struct Plan: Decodable, Equatable {
        let state: String
        let done: Int?
        let left: Int?
        let moved: Int?
        let daily_done: Int?
        let daily_left: Int?
        let items: [PlanItem]?
    }
    struct Hidden: Decodable, Equatable {
        let in_progress: Int
        let waiting: Int
    }

    let format: Int
    let date: String
    let scope: String
    let in_progress: [Project]
    let waiting: [Question]
    let today: Plan
    let hidden: Hidden
    let problems: [String]
}

struct ProjectGroup: Equatable {
    let name: String
    let projects: [PortfolioState.Project]
}

extension PortfolioState {
    /// 題名を伏せた分も含めた件数
    var projectCount: Int { in_progress.count + hidden.in_progress }
    var waitingCount: Int { waiting.count + hidden.waiting }

    /// 今日の計画の行の数（毎日の決まった作業は含めない）。計画を読めない日は nil
    var planTotal: Int? {
        guard today.state == "ok" else { return nil }
        return (today.done ?? 0) + (today.left ?? 0) + (today.moved ?? 0)
    }

    /// メニューバーの文字。答えを待っている質問があれば件数を添える
    var barTitle: String { waitingCount > 0 ? " P \(waitingCount)" : " P" }

    var summary: String {
        let plan = planTotal.map { $0 > 0 ? "\(today.done ?? 0)/\($0)" : "行なし" } ?? (today.state == "missing" ? "なし" : "読めない")
        return "進行中 \(projectCount) · 答え待ち \(waitingCount) · 今日の計画 \(plan)"
    }

    var progress: String {
        switch today.state {
        case "missing": return "今日の計画はまだありません。会話で /ppm-plan を使うと作れます。"
        case "ok": break
        default: return "今日の計画を読めません。完了の割合は出せません。"
        }
        guard let total = planTotal, total > 0 else { return "今日の計画に行がありません。" }
        let done = today.done ?? 0, moved = today.moved ?? 0
        return "完了 \(done) / \(total) · \(done * 100 / total)%" + (moved > 0 ? "（繰り越しなど \(moved)）" : "")
    }

    /// 毎日の決まった作業（無ければ nil）
    var daily: String? {
        let done = today.daily_done ?? 0, total = done + (today.daily_left ?? 0)
        return today.state == "ok" && total > 0 ? "毎日の決まった作業 \(done) / \(total)" : nil
    }

    /// 進行中の案件を、仕事（小区分ごと）→ 私生活 の順にまとめる。中の順番は一覧のまま
    var groups: [ProjectGroup] {
        var names: [String] = [], found: [String: [Project]] = [:]
        for project in in_progress.filter({ $0.group != "private" }) + in_progress.filter({ $0.group == "private" }) {
            let head = project.group == "private" ? "私生活" : "仕事"
            let name = project.subgroup.map { "\(head) · \($0)" } ?? head
            if found[name] == nil { names.append(name) }
            found[name, default: []].append(project)
        }
        return names.map { ProjectGroup(name: $0, projects: found[$0]!) }
    }
}

extension PortfolioState.Project {
    /// 題名の下に添える1行（無ければ空）
    func note(today: String) -> String {
        var parts: [String] = []
        if status == "blocked" { parts.append("止まっている") }
        // どちらも YYYY-MM-DD なので、文字の順がそのまま日付の順
        if let deadline { parts.append(deadline < today ? "期限 \(deadline)（過ぎています）" : "期限 \(deadline)") }
        if waiting > 0 { parts.append("答え待ち \(waiting)") }
        if let ready = ready_tasks, ready > 0 { parts.append("始める時期の来たタスク \(ready)") }
        return parts.joined(separator: " · ")
    }
}

struct LoadError: Error, Equatable { let message: String }

/// どのリポジトリを、どの Python で、どの範囲まで読むか。build.py が Info.plist に書いた値を使う。既定の場所は持たない
struct Source: Equatable {
    let root: URL
    let python: String
    let full: Bool

    static func from(_ value: (String) -> Any?) -> Result<Source, LoadError> {
        guard let root = value("PPMRoot") as? String, root.hasPrefix("/"),
              let python = value("PPMPython") as? String, python.hasPrefix("/") else {
            return .failure(LoadError(message: "読むリポジトリが設定されていません。build.py に --repo を付けて、ビルドし直してください。"))
        }
        return .success(Source(root: URL(fileURLWithPath: root), python: python, full: value("PPMScope") as? String == "full"))
    }

    static let scripts = [".claude/skills/ppm/ppm_state.py", ".cursor/skills/ppm/ppm_state.py"]
    var script: URL? {
        Source.scripts.map { root.appendingPathComponent($0) }.first { FileManager.default.fileExists(atPath: $0.path) }
    }
}

struct Reader {
    let source: Source
    var timeout: TimeInterval = 60

    static func decode(_ data: Data) -> Result<PortfolioState, LoadError> {
        struct Head: Decodable { let format: Int }
        let decoder = JSONDecoder()
        guard let head = try? decoder.decode(Head.self, from: data) else {
            return .failure(LoadError(message: "状態の JSON を読めません。"))
        }
        guard head.format == PortfolioState.format else {
            return .failure(LoadError(message: "状態の形の番号が \(head.format) です。このアプリが読めるのは \(PortfolioState.format) です。PPMBar を新しくしてください。"))
        }
        do { return .success(try decoder.decode(PortfolioState.self, from: data)) } catch {
            return .failure(LoadError(message: "状態の JSON の欄が足りないか、形が違います。"))
        }
    }

    /// ppm_state.py を1回起動して読む。時間がかかるので、画面のスレッドでは呼ばない
    func load() -> Result<PortfolioState, LoadError> {
        guard let script = source.script else {
            return .failure(LoadError(message: "ppm_state.py が見つかりません。リポジトリを移したときは、ビルドし直してください。"))
        }
        let process = Process(), out = Pipe(), err = Pipe()
        process.executableURL = URL(fileURLWithPath: source.python)
        process.arguments = ["-B", script.path, "--root", source.root.path] + (source.full ? ["--full"] : [])
        process.currentDirectoryURL = source.root
        process.environment = ProcessInfo.processInfo.environment.merging(["PYTHONUTF8": "1"]) { $1 }
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = out
        process.standardError = err
        let ended = DispatchSemaphore(value: 0)
        process.terminationHandler = { _ in ended.signal() }
        do { try process.run() } catch {
            return .failure(LoadError(message: "Python を起動できません（\(source.python)）。Python を入れ替えたときは、ビルドし直してください。"))
        }
        // 出力が多いと、読まずに待つだけでは相手が止まるので、終わりを待つ間に別のスレッドで読む
        final class Box: @unchecked Sendable { var data = Data() }
        let outBox = Box(), errBox = Box(), reads = DispatchGroup()
        for (pipe, box) in [(out, outBox), (err, errBox)] {
            DispatchQueue.global(qos: .utility).async(group: reads) { box.data = pipe.fileHandleForReading.readDataToEndOfFile() }
        }
        if ended.wait(timeout: .now() + timeout) == .timedOut {
            process.terminate()
            if ended.wait(timeout: .now() + 2) == .timedOut { kill(process.processIdentifier, SIGKILL) }
            return .failure(LoadError(message: "\(Int(timeout))秒たっても状態を読み終わりませんでした。"))
        }
        guard reads.wait(timeout: .now() + 5) == .success else {
            return .failure(LoadError(message: "状態の出力を最後まで読めませんでした。"))
        }
        guard process.terminationStatus == 0 else {
            let lines = String(decoding: errBox.data, as: UTF8.self).split(separator: "\n")
            let reason = lines.last(where: { $0.contains("[HOLD]") }) ?? lines.last ?? "理由の出力なし"
            return .failure(LoadError(message: "状態を読めません（終了コード \(process.terminationStatus)）: \(reason)"))
        }
        return Reader.decode(outBox.data)
    }
}
