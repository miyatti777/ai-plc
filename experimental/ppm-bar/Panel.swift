// PPMBar の画面。読んだ状態を並べるだけで、書き換える操作は持たない。
import AppKit
import Combine
import SwiftUI

final class Model: ObservableObject {
    @Published private(set) var state: PortfolioState?
    @Published private(set) var error: String?
    @Published private(set) var loadedAt: Date?
    @Published private(set) var loading = false
    @Published var projectsOpen = false
    private let reader: Reader?
    private let queue = DispatchQueue(label: "local.aiplc.ppm-bar.read", qos: .utility)
    private var timer: Timer?

    init(source: Result<Source, LoadError>) {
        switch source {
        case .success(let source): reader = Reader(source: source)
        case .failure(let problem): reader = nil; error = problem.message
        }
    }

    /// 60秒ごとと、スリープから戻ったときに読み直す
    func start() {
        reload()
        timer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in self?.reload() }
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in self?.reload() }
    }

    func reload() {
        guard let reader, !loading else { return }
        loading = true
        queue.async { [weak self] in
            let result = reader.load()
            DispatchQueue.main.async { self?.apply(result) }
        }
    }

    /// 読めなかったときは、最後に読めた内容を残して理由を添える
    func apply(_ result: Result<PortfolioState, LoadError>, at date: Date = Date()) {
        loading = false
        switch result {
        case .success(let value): state = value; error = nil; loadedAt = date
        case .failure(let problem): error = problem.message
        }
    }
}

struct Panel: View {
    @ObservedObject var model: Model

    private func heading(_ title: String, _ note: String? = nil) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.headline)
            if let note { small(note) }
        }
    }

    private func small(_ text: String) -> some View {
        Text(text).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }

    private func line(_ text: String) -> some View {
        Text(text).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
    }

    private func card<Content: View>(_ color: Color, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8, content: content)
            .padding(12).frame(maxWidth: .infinity, alignment: .leading).background(color).cornerRadius(10)
    }

    private func planRow(_ item: PortfolioState.PlanItem) -> some View {
        HStack(alignment: .top, spacing: 9) {
            Image(systemName: item.done ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(item.done ? Color.green : Color.secondary).padding(.top, 2)
                .accessibilityLabel(item.done ? "完了" : "未完了")
            VStack(alignment: .leading, spacing: 2) {
                line(item.title)
                if let moved = item.moved { small(moved) }
            }
        }
    }

    @ViewBuilder private func questions(_ s: PortfolioState) -> some View {
        if s.waitingCount > 0 {
            card(Color.orange.opacity(0.12)) {
                heading("あなたの答えを待っている質問 · \(s.waitingCount)")
                ForEach(Array(s.waiting.enumerated()), id: \.offset) { _, q in
                    VStack(alignment: .leading, spacing: 2) {
                        line(q.question)
                        small(q.since.map { "\(q.title) · \($0) から" } ?? q.title)
                    }
                }
                if s.hidden.waiting > 0 { small("ほかに、題名を伏せた質問が \(s.hidden.waiting)件あります") }
            }
        }
    }

    @ViewBuilder private func plan(_ s: PortfolioState) -> some View {
        let items = s.today.items ?? []
        VStack(alignment: .leading, spacing: 12) {
            heading("今日の計画")
            Text(s.progress).font(.subheadline).fixedSize(horizontal: false, vertical: true)
            if items.contains(where: \.first) {
                card(Color.accentColor.opacity(0.08)) {
                    small("最初の1件")
                    ForEach(Array(items.filter(\.first).enumerated()), id: \.offset) { _, item in planRow(item) }
                }
            }
            ForEach(Array(items.filter { !$0.first }.enumerated()), id: \.offset) { _, item in planRow(item) }
            if let daily = s.daily { small(daily) }
        }
    }

    private func projects(_ s: PortfolioState) -> some View {
        DisclosureGroup(isExpanded: $model.projectsOpen) {
            VStack(alignment: .leading, spacing: 18) {
                ForEach(s.groups, id: \.name) { group in
                    VStack(alignment: .leading, spacing: 10) {
                        Text("\(group.name) · \(group.projects.count)").font(.subheadline.weight(.semibold))
                        ForEach(Array(group.projects.enumerated()), id: \.offset) { _, project in
                            VStack(alignment: .leading, spacing: 2) {
                                line(project.title)
                                let note = project.note(today: s.date)
                                if !note.isEmpty { small(note) }
                            }
                        }
                    }
                }
                if s.hidden.in_progress > 0 { small("題名を伏せた案件が \(s.hidden.in_progress)件あります") }
                if s.projectCount == 0 { small("進行中の案件はありません") }
            }.padding(.top, 12).frame(maxWidth: .infinity, alignment: .leading)
        } label: { heading("進行中の案件 · \(s.projectCount)") }
    }

    private func problems(_ title: String, _ list: [String]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            heading(title)
            ForEach(Array(list.enumerated()), id: \.offset) { _, text in
                Text(text).font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
        }
    }

    var content: some View {
        VStack(alignment: .leading, spacing: 22) {
            if let error = model.error {
                problems(model.state == nil ? "状態を読めません" : "読み直せませんでした。下は最後に読めた内容です", [error])
            }
            if let s = model.state {
                questions(s)
                plan(s)
                projects(s)
                if !s.problems.isEmpty { problems("読めなかった所", s.problems) }
            } else if model.error == nil {
                Text("読み込んでいます…").foregroundStyle(.secondary)
            }
        }.padding(20).frame(maxWidth: .infinity, alignment: .leading)
    }

    private var footer: String {
        guard let date = model.loadedAt else { return "まだ読めていません" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "ja_JP")
        f.dateFormat = "M/d HH:mm:ss"
        return "\(f.string(from: date)) に読んだ内容"
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    Text("PPM").font(.system(size: 23, weight: .semibold, design: .rounded))
                    small(model.state?.date ?? "")
                }
                Spacer()
                Button { model.reload() } label: { Label("更新", systemImage: "arrow.clockwise") }.disabled(model.loading)
            }.padding(20)
            Divider()
            ScrollView { content }
            Divider()
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    Text(footer).font(.caption)
                    Text("見るだけ · 60秒ごとと、開いたときに読み直します").font(.caption2).foregroundStyle(.secondary)
                }
                Spacer()
                Button("終了") { NSApp.terminate(nil) }.buttonStyle(.borderless)
            }.padding(.horizontal, 20).padding(.vertical, 12)
        }.frame(width: 470, height: 640)
    }
}
