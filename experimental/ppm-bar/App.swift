// PPMBar のメニューバーの部分。アイコンを押すとパネルが開く。Dock には出ない。
import AppKit
import Combine
import SwiftUI

final class Delegate: NSObject, NSApplicationDelegate {
    private var item: NSStatusItem?
    private let popover = NSPopover()
    private var model: Model?
    private var badge: AnyCancellable?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // 同じ場所のアプリが動いていれば、そちらのパネルを開いて終わる
        let own = ProcessInfo.processInfo.processIdentifier
        if NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "").contains(where: {
            $0.processIdentifier != own && $0.bundleURL?.standardizedFileURL == Bundle.main.bundleURL.standardizedFileURL
        }) {
            NSWorkspace.shared.open(Bundle.main.bundleURL)
            NSApp.terminate(nil)
            return
        }
        let model = Model(source: Source.from { Bundle.main.object(forInfoDictionaryKey: $0) })
        self.model = model
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        self.item = item
        item.button?.image = NSImage(systemSymbolName: "checklist", accessibilityDescription: "PPM")
        item.button?.title = " P"
        item.button?.toolTip = "PPM"
        item.button?.target = self
        item.button?.action = #selector(toggle)
        badge = model.$state.receive(on: RunLoop.main).sink { [weak item] state in
            item?.button?.title = state?.barTitle ?? " P"
            item?.button?.toolTip = state.map { "PPM · \($0.summary)" } ?? "PPM"
        }
        popover.behavior = .transient
        popover.contentSize = NSSize(width: 470, height: 640)
        popover.contentViewController = NSHostingController(rootView: Panel(model: model))
        model.start()
        // 自分で起動したときに、メニューバーのどこにあるか分かるように開く
        DispatchQueue.main.async { self.toggle() }
    }

    @objc func toggle() {
        guard let button = item?.button else { return }
        if popover.isShown { popover.performClose(nil); return }
        model?.reload()
        NSApp.activate(ignoringOtherApps: true)
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !popover.isShown { toggle() }
        return false
    }
}

@main enum Launcher {
    static func main() {
        let app = NSApplication.shared, delegate = Delegate()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.run()
    }
}
