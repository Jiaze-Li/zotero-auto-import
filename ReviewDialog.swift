import AppKit
import Foundation
import SwiftUI

struct ReviewItem: Identifiable, Codable {
    let id: String          // sha256 digest
    let filename: String
    let title: String
    let doi: String
    let collectionKey: String
    let collectionPath: String
    let reason: String
}

struct ReviewPayload: Codable {
    let items: [ReviewItem]
    let modeLabel: String
}

struct ReviewResult: Codable {
    let acceptedIds: [String]
    let ignoredIds: [String]
}

final class ReviewModel: ObservableObject {
    @Published var items: [ReviewItem]
    let modeLabel: String
    var ignoredIds: [String] = []
    private var finished = false

    init(payload: ReviewPayload) {
        self.items = payload.items
        self.modeLabel = payload.modeLabel
    }

    func ignoreItem(id: String) {
        ignoredIds.append(id)
        items.removeAll { $0.id == id }
        if items.isEmpty {
            finish(acceptedIds: [])
        }
    }

    func ignoreAll() {
        ignoredIds.append(contentsOf: items.map { $0.id })
        items.removeAll()
        finish(acceptedIds: [])
    }

    func acceptAll() {
        let accepted = items.map { $0.id }
        finish(acceptedIds: accepted)
    }

    private func finish(acceptedIds: [String]) {
        guard !finished else { return }
        finished = true
        let result = ReviewResult(acceptedIds: acceptedIds, ignoredIds: ignoredIds)
        if let data = try? JSONEncoder().encode(result),
           let out = String(data: data, encoding: .utf8) {
            print(out)
            fflush(stdout)
        }
        NSApp.terminate(nil)
    }
}

struct ReviewWindowView: View {
    @ObservedObject var model: ReviewModel

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            headerView
            Divider()
            ScrollView {
                VStack(spacing: 0) {
                    ForEach(model.items) { item in
                        HStack(alignment: .top, spacing: 8) {
                            ReviewItemRow(item: item)
                            Button("Ignore") {
                                model.ignoreItem(id: item.id)
                            }
                            .font(.caption)
                            .padding(.top, 8)
                            .padding(.trailing, 14)
                        }
                        Divider()
                            .padding(.leading, 40)
                    }
                }
            }
            .frame(minHeight: 120, maxHeight: 380)
            Divider()
            footerView
        }
        .frame(minWidth: 580, minHeight: 280)
    }

    private var headerView: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Review Zotero Paper Imports")
                .font(.headline)
            HStack(spacing: 6) {
                Text("\(model.items.count) published paper(s) ready")
                    .foregroundStyle(.secondary)
                Text("·")
                    .foregroundStyle(.secondary)
                Text(model.modeLabel)
                    .foregroundStyle(.secondary)
            }
            .font(.caption)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
    }

    private var footerView: some View {
        HStack {
            Text("Originals will be moved to Trash after import.")
                .font(.caption)
                .foregroundStyle(.secondary)
            Spacer(minLength: 0)
            Button("Ignore All") {
                model.ignoreAll()
            }
            .keyboardShortcut(.cancelAction)

            Button("Accept All") {
                model.acceptAll()
            }
            .buttonStyle(.borderedProminent)
            .keyboardShortcut(.defaultAction)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
    }
}

struct ReviewItemRow: View {
    let item: ReviewItem

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "plus.circle.fill")
                .foregroundStyle(.green)
                .frame(width: 16)
                .font(.system(size: 13, weight: .semibold))
                .padding(.top, 3)

            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    Text(item.title)
                        .font(.body)
                        .fontWeight(.medium)
                        .lineLimit(1)
                    Text("DOI Verified")
                        .font(.caption2)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Color.green.opacity(0.12), in: RoundedRectangle(cornerRadius: 4))
                        .foregroundStyle(.green)
                }

                HStack(spacing: 6) {
                    Text("DOI: \(item.doi)")
                        .foregroundStyle(.secondary)
                    Text("·")
                        .foregroundStyle(.secondary)
                    Text("Collection: \(item.collectionPath)")
                        .foregroundStyle(.secondary)
                }
                .font(.caption)

                if !item.reason.isEmpty {
                    Text(item.reason)
                        .font(.caption)
                        .foregroundStyle(.primary.opacity(0.82))
                        .lineLimit(2)
                }
            }

            Spacer(minLength: 8)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let model: ReviewModel
    var window: NSWindow?

    init(model: ReviewModel) {
        self.model = model
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let rootView = ReviewWindowView(model: model)
        let hosting = NSHostingView(rootView: rootView)
        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 620, height: 320),
            styleMask: [.titled, .closable, .resizable],
            backing: .buffered,
            defer: false
        )
        win.title = "Zotero Auto-Import"
        win.contentView = hosting
        win.center()
        win.level = .floating
        win.delegate = self
        win.makeKeyAndOrderFront(nil)
        self.window = win
        NSApp.setActivationPolicy(.accessory)
        NSApp.activate(ignoringOtherApps: true)
    }

    func windowWillClose(_ notification: Notification) {
        if !model.items.isEmpty {
            model.ignoreAll()
        }
    }
}

guard CommandLine.arguments.count >= 2 else {
    fputs("Usage: ZoteroReviewDialog <payload.json>\n", stderr)
    exit(2)
}

let payloadURL = URL(fileURLWithPath: CommandLine.arguments[1])
let data = try Data(contentsOf: payloadURL)
let payload = try JSONDecoder().decode(ReviewPayload.self, from: data)
let model = ReviewModel(payload: payload)

let app = NSApplication.shared
let delegate = AppDelegate(model: model)
app.delegate = delegate
app.run()
