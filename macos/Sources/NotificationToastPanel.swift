import AppKit
import SwiftUI

struct ToastNotificationEvent: Codable, Identifiable, Equatable {
    let id: String
    let ts: Double
    let kind: String
    let title: String
    let message: String
    let account: String?
    let resumeMessage: String?
    let appName: String?

    var accentColor: Color {
        switch kind {
        case "switch_resume", "switch": return .blue
        case "recovery": return .green
        case "prereset": return .orange
        case "exhausted": return .red
        default: return .accentColor
        }
    }

    var badgeSymbol: String {
        switch kind {
        case "switch_resume", "switch": return "arrow.triangle.2.circlepath"
        case "recovery": return "checkmark.circle.fill"
        case "prereset": return "clock.badge.exclamationmark"
        case "exhausted": return "exclamationmark.triangle.fill"
        default: return "bell.fill"
        }
    }

    var durationSeconds: TimeInterval {
        switch kind {
        case "switch_resume", "switch": return 10.0
        default: return 8.0
        }
    }

    enum CodingKeys: String, CodingKey {
        case id, ts, kind, title, message, account
        case resumeMessage = "resume_message"
        case appName = "app_name"
    }
}

struct ActiveToast: Identifiable {
    let event: ToastNotificationEvent
    let shownAt: Date
    let expiresAt: Date

    var id: String { event.id }
}

final class NonActivatingToastPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

@MainActor
final class NotificationToastController {
    private var panel: NonActivatingToastPanel?
    private let appState: AppState

    init(appState: AppState) {
        self.appState = appState
    }

    func sync(visible: Bool) {
        if visible {
            show()
        } else {
            hide()
        }
    }

    private func show() {
        if panel == nil {
            let p = NonActivatingToastPanel(
                contentRect: NSRect(x: 0, y: 0, width: 368, height: 112),
                styleMask: [.nonactivatingPanel, .borderless, .fullSizeContentView],
                backing: .buffered,
                defer: false
            )
            p.isOpaque = false
            p.backgroundColor = .clear
            p.hasShadow = true
            p.level = .floating
            p.isFloatingPanel = true
            p.hidesOnDeactivate = false
            p.ignoresMouseEvents = false
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
            p.contentView = NSHostingView(rootView: ToastCardView(appState: appState))
            panel = p
        }

        resizeAndPosition()
        panel?.orderFrontRegardless()
        DispatchQueue.main.async { [weak self] in
            self?.resizeAndPosition()
        }
    }

    private func resizeAndPosition() {
        guard let p = panel,
              let host = p.contentView as? NSHostingView<ToastCardView> else { return }
        host.layoutSubtreeIfNeeded()
        let fit = host.fittingSize
        p.setContentSize(NSSize(width: 368, height: max(96, fit.height)))
        guard let screen = NSScreen.main ?? NSScreen.screens.first else { return }
        let visible = screen.visibleFrame
        let x = visible.maxX - p.frame.width - 16
        let y = visible.maxY - p.frame.height - 14
        p.setFrameOrigin(NSPoint(x: x, y: y))
    }

    private func hide() {
        panel?.orderOut(nil)
    }
}

struct ToastCardView: View {
    @ObservedObject var appState: AppState

    var body: some View {
        if let toast = appState.activeToast {
            let ev = toast.event
            let total = max(1.0, toast.expiresAt.timeIntervalSince(toast.shownAt))
            let rem = max(0.0, toast.expiresAt.timeIntervalSince(appState.toastTick))
            let progress = min(1.0, max(0.0, rem / total))

            VStack(spacing: 0) {
                Rectangle()
                    .fill(ev.accentColor)
                    .frame(height: 2.5)

                VStack(alignment: .leading, spacing: 9) {
                    HStack(alignment: .top, spacing: 10) {
                        ZStack(alignment: .bottomTrailing) {
                            Image(nsImage: NSApp.applicationIconImage)
                                .resizable()
                                .frame(width: 34, height: 34)
                                .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                            Image(systemName: ev.badgeSymbol)
                                .font(.system(size: 8.5, weight: .bold))
                                .foregroundColor(.white)
                                .frame(width: 14, height: 14)
                                .background(ev.accentColor)
                                .clipShape(Circle())
                                .overlay(Circle().stroke(Color(NSColor.windowBackgroundColor), lineWidth: 1.5))
                                .offset(x: 3, y: 3)
                        }
                        .frame(width: 36, height: 36)

                        VStack(alignment: .leading, spacing: 2.5) {
                            Text(ev.title)
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundColor(.primary)
                                .lineLimit(1)
                            Text(ev.message)
                                .font(.system(size: 11.5))
                                .foregroundColor(.secondary)
                                .lineLimit(2)
                                .fixedSize(horizontal: false, vertical: true)
                        }

                        Spacer(minLength: 4)

                        Button {
                            appState.dismissToast()
                        } label: {
                            Image(systemName: "xmark")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundColor(.secondary)
                                .frame(width: 18, height: 18)
                        }
                        .buttonStyle(.plain)
                        .help("关闭提醒")
                    }

                    // Action buttons tailored to event kind
                    HStack(spacing: 7) {
                        Spacer(minLength: 0)
                        if ev.kind == "switch_resume" {
                            let resumeMsg = (ev.resumeMessage?.isEmpty == false) ? ev.resumeMessage! : "继续"
                            Button("切到 Codex") {
                                appState.openCodexApp(appName: ev.appName)
                                appState.dismissToast()
                            }
                            .controlSize(.small)
                            .buttonStyle(.bordered)

                            Button("复制「\(resumeMsg)」并切到 Codex") {
                                appState.copyResumeAndOpenCodex(message: resumeMsg, appName: ev.appName)
                            }
                            .controlSize(.small)
                            .buttonStyle(.borderedProminent)
                            .tint(.blue)
                        } else if ev.kind == "switch" {
                            Button("打开面板") {
                                appState.dismissToast()
                                appState.onOpenDashboard?()
                            }
                            .controlSize(.small)
                            .buttonStyle(.bordered)

                            Button("切到 Codex") {
                                appState.openCodexApp(appName: ev.appName)
                                appState.dismissToast()
                            }
                            .controlSize(.small)
                            .buttonStyle(.borderedProminent)
                            .tint(.blue)
                        } else {
                            Button("知道了") {
                                appState.dismissToast()
                            }
                            .controlSize(.small)
                            .buttonStyle(.bordered)

                            Button("打开面板") {
                                appState.dismissToast()
                                appState.selectedSection = .accounts
                                appState.onOpenDashboard?()
                            }
                            .controlSize(.small)
                            .buttonStyle(.borderedProminent)
                            .tint(ev.accentColor)
                        }
                    }
                }
                .padding(12)

                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        Rectangle().fill(Color.primary.opacity(0.06))
                        Rectangle()
                            .fill(ev.accentColor.opacity(0.72))
                            .frame(width: geo.size.width * CGFloat(progress))
                    }
                }
                .frame(height: 2.5)
            }
            .frame(width: 368)
            .background(.regularMaterial)
            .overlay(
                RoundedRectangle(cornerRadius: 13, style: .continuous)
                    .stroke(ev.accentColor.opacity(0.28), lineWidth: 1)
            )
            .clipShape(RoundedRectangle(cornerRadius: 13, style: .continuous))
        } else {
            EmptyView()
        }
    }
}
