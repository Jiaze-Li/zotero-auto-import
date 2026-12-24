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

struct CollectionOption: Codable {
    let key: String         // "" is My Library
    let path: String
}

struct ReviewPayload: Codable {
    let items: [ReviewItem]
    let collections: [CollectionOption]
    let modeLabel: String
}

struct ReviewResult: Codable {
    let acceptedIds: [String]
    let ignoredIds: [String]
    let collectionKeys: [String: String]   // accepted item id -> chosen collection key
}

final class ReviewModel: ObservableObject {
    @Published var items: [ReviewItem]
    @Published var selection: [String: String] = [:]
    let collections: [CollectionOption]
    let modeLabel: String
    var ignoredIds: [String] = []
    private var finished = false

    init(payload: ReviewPayload) {
        self.items = payload.items
        self.modeLabel = payload.modeLabel
        self.collections = [CollectionOption(key: "", path: "My Library")] + payload.collections
        let known = Set(collections.map { $0.key })
        for item in payload.items {
            selection[item.id] = known.contains(item.collectionKey) ? item.collectionKey : ""
        }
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
        let result = ReviewResult(
            acceptedIds: acceptedIds,
            ignoredIds: ignoredIds,
            collectionKeys: selection.filter { acceptedIds.contains($0.key) }
        )
        if let data = try? JSONEncoder().encode(result),
           let out = String(data: data, encoding: .utf8) {
            print(out)
            fflush(stdout)
        }
        NSApp.terminate(nil)
    }
}

private struct ListHeightKey: PreferenceKey {
    static let defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        value = max(value, nextValue())
    }
}

struct ReviewWindowView: View {
    @ObservedObject var model: ReviewModel
    @FocusState private var focusedItem: String?
    @State private var listHeight: CGFloat = 0
    private let maxListHeight: CGFloat = 420

    private var isSingle: Bool { model.items.count == 1 }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            headerView
            Divider()
            ScrollView {
                listView
                    .background(GeometryReader { geo in
                        Color.clear.preference(key: ListHeightKey.self, value: geo.size.height)
                    })
            }
            .frame(height: min(listHeight, maxListHeight))
            .onPreferenceChange(ListHeightKey.self) { listHeight = $0 }
            Divider()
            footerView
        }
        .frame(width: 620)
        .fixedSize()
        // Keep initial keyboard focus off the Ignore buttons: ignoring is remembered.
        // The window opens without keyboard focus, so set this when the user clicks into it.
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didBecomeKeyNotification)) { _ in
            DispatchQueue.main.async { focusedItem = model.items.first?.id }
        }
    }

    private var headerView: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text("Review Zotero Paper Imports")
                .font(.headline)
            Text("\(model.items.count) paper\(isSingle ? "" : "s") · \(model.modeLabel)")
                .font(.callout)
                .foregroundStyle(.secondary)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
    }

    private var listView: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(model.items) { item in
                if item.id != model.items.first?.id {
                    Divider().padding(.leading, 16)
                }
                rowView(item)
            }
        }
    }

    private func rowView(_ item: ReviewItem) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 12) {
                Text(item.title)
                    .font(.title3)
                    .fontWeight(.semibold)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                    .help("\(item.title)\n\(item.filename)")
                Spacer(minLength: 0)
                if !isSingle {
                    Button("Ignore") { model.ignoreItem(id: item.id) }
                        .controlSize(.small)
                }
            }

            if !item.reason.isEmpty {
                Text(item.reason)
                    .foregroundStyle(.secondary)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
            }

            HStack(spacing: 8) {
                Image(systemName: "folder")
                    .foregroundStyle(.secondary)
                Picker("Collection", selection: Binding(
                    get: { model.selection[item.id] ?? "" },
                    set: { model.selection[item.id] = $0 }
                )) {
                    ForEach(model.collections, id: \.key) { Text($0.path).tag($0.key) }
                }
                .labelsHidden()
                .focused($focusedItem, equals: item.id)
                .frame(maxWidth: 380, alignment: .leading)
                Spacer(minLength: 0)
                doiView(item.doi)
            }
            .padding(.top, 2)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
    }

    @ViewBuilder
    private func doiView(_ doi: String) -> some View {
        if let url = URL(string: "https://doi.org/\(doi)") {
            Link(destination: url) {
                HStack(spacing: 3) {
                    Text(doi).lineLimit(1).truncationMode(.middle)
                    Image(systemName: "arrow.up.right")
                }
            }
            .font(.callout)
            .help(url.absoluteString)
        } else {
            Text(doi).font(.callout).foregroundStyle(.secondary)
        }
    }

    private var footerView: some View {
        HStack {
            Text("Originals move to Trash after import.")
                .font(.callout)
                .foregroundStyle(.secondary)
            Spacer(minLength: 0)
            Button(isSingle ? "Ignore" : "Ignore All") {
                model.ignoreAll()
            }
            .keyboardShortcut(.cancelAction)

            Button(isSingle ? "Import" : "Import All") {
                model.acceptAll()
            }
            .buttonStyle(.borderedProminent)
            .keyboardShortcut(.defaultAction)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let model: ReviewModel
    var window: NSWindow?

    init(model: ReviewModel) {
        self.model = model
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        // The hosting controller keeps the window sized to its content.
        let hosting = NSHostingController(rootView: ReviewWindowView(model: model))
        hosting.sizingOptions = .preferredContentSize
        let win = NSWindow(contentViewController: hosting)
        win.styleMask = [.titled, .closable]
        win.title = "Zotero Auto-Import"
        win.layoutIfNeeded()
        win.center()
        win.level = .floating
        win.delegate = self
        self.window = win
        // Show on top without activating: keys typed in another app must not import or ignore papers.
        NSApp.setActivationPolicy(.accessory)
        win.orderFrontRegardless()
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
