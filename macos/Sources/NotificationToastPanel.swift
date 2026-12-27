import AppKit
import SwiftUI

// MARK: - AIWEKO OS Design Palette (adaptive Light / Dark)

private enum ToastTheme {
    private static func dynamic(light: UInt32, dark: UInt32, lightA: CGFloat = 1, darkA: CGFloat = 1) -> Color {
        let ns = NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            let hex = isDark ? dark : light
            let a = isDark ? darkA : lightA
            return NSColor(
                srgbRed: CGFloat((hex >> 16) & 0xFF) / 255.0,
                green: CGFloat((hex >> 8) & 0xFF) / 255.0,
                blue: CGFloat(hex & 0xFF) / 255.0,
                alpha: a
            )
        }
        return Color(ns)
    }

    static let surface   = dynamic(light: 0xFFFFFF, dark: 0x1A1B1F)
    static let surface2  = dynamic(light: 0xFAFAF8, dark: 0x202126)
    static let grayTint  = dynamic(light: 0xF0F0EE, dark: 0x26272E)
    static let ink       = dynamic(light: 0x1B1C1E, dark: 0xF2F2F0)
    static let ink2      = dynamic(light: 0x5C5F66, dark: 0xA7AAB3)
    static let ink3      = dynamic(light: 0x9A9DA6, dark: 0x6D7079)
    static let line      = dynamic(light: 0x14161A, dark: 0xFFFFFF, lightA: 0.09, darkA: 0.10)
    static let line2     = dynamic(light: 0x14161A, dark: 0xFFFFFF, lightA: 0.15, darkA: 0.17)

    static let amber     = Color(red: 0xF2 / 255.0, green: 0xA0 / 255.0, blue: 0x07 / 255.0)
    static let amber2    = Color(red: 0xFF / 255.0, green: 0xB5 / 255.0, blue: 0x2E / 255.0)
    static let amberInk  = Color(red: 0x3A / 255.0, green: 0x27 / 255.0, blue: 0x03 / 255.0)
    static let mint      = Color(red: 0x12 / 255.0, green: 0xB9 / 255.0, blue: 0x81 / 255.0)
    static let red       = Color(red: 0xE5 / 255.0, green: 0x48 / 255.0, blue: 0x4D / 255.0)
    static let blue      = Color(red: 0x4C / 255.0, green: 0x7D / 255.0, blue: 0xD9 / 255.0)

    static let amberGradient = LinearGradient(
        colors: [amber2, amber],
        startPoint: .topLeading,
        endPoint: .bottomTrailing
    )
}

private struct ToastAccentCap: Shape {
    func path(in rect: CGRect) -> Path {
        let r = min(rect.height, 4.0)
        var p = Path()
        p.move(to: CGPoint(x: rect.minX, y: rect.minY))
        p.addLine(to: CGPoint(x: rect.maxX, y: rect.minY))
        p.addLine(to: CGPoint(x: rect.maxX, y: rect.maxY - r))
        p.addQuadCurve(to: CGPoint(x: rect.maxX - r, y: rect.maxY), control: CGPoint(x: rect.maxX, y: rect.maxY))
        p.addLine(to: CGPoint(x: rect.minX + r, y: rect.maxY))
        p.addQuadCurve(to: CGPoint(x: rect.minX, y: rect.maxY - r), control: CGPoint(x: rect.minX, y: rect.maxY))
        p.closeSubpath()
        return p
    }
}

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
        case "switch_resume", "switch", "prereset": return ToastTheme.amber
        case "recovery": return ToastTheme.mint
        case "exhausted": return ToastTheme.red
        default: return ToastTheme.blue
        }
    }

    var badgeSymbol: String {
        switch kind {
        case "switch_resume", "switch": return "arrow.triangle.2.circlepath"
        case "recovery": return "checkmark"
        case "prereset": return "clock"
        case "exhausted": return "exclamationmark"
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
                contentRect: NSRect(x: 0, y: 0, width: 376, height: 118),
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
        p.setContentSize(NSSize(width: 376, height: max(100, fit.height)))
        guard let screen = NSScreen.main ?? NSScreen.screens.first else { return }
        let visible = screen.visibleFrame
        let x = visible.maxX - p.frame.width - 18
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
                HStack {
                    ToastAccentCap()
                        .fill(ev.accentColor)
                        .frame(height: 3.5)
                }
                .padding(.horizontal, 24)

                VStack(alignment: .leading, spacing: 11) {
                    HStack(alignment: .top, spacing: 11) {
                        ZStack(alignment: .bottomTrailing) {
                            Image(nsImage: NSApp.applicationIconImage)
                                .resizable()
                                .frame(width: 36, height: 36)
                                .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                                        .stroke(ToastTheme.line, lineWidth: 1)
                                )
                            Image(systemName: ev.badgeSymbol)
                                .font(.system(size: 8.5, weight: .bold))
                                .foregroundColor(.white)
                                .frame(width: 15, height: 15)
                                .background(ev.accentColor)
                                .clipShape(Circle())
                                .overlay(Circle().stroke(ToastTheme.surface, lineWidth: 1.8))
                                .offset(x: 3, y: 3)
                        }
                        .frame(width: 38, height: 38)

                        VStack(alignment: .leading, spacing: 3) {
                            Text(ev.title)
                                .font(.system(size: 14, weight: .bold))
                                .foregroundColor(ToastTheme.ink)
                                .lineLimit(1)
                            Text(ev.message)
                                .font(.system(size: 12))
                                .foregroundColor(ToastTheme.ink2)
                                .lineLimit(2)
                                .fixedSize(horizontal: false, vertical: true)
                        }

                        Spacer(minLength: 4)

                        Button {
                            appState.dismissToast()
                        } label: {
                            Image(systemName: "xmark")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundColor(ToastTheme.ink3)
                                .frame(width: 20, height: 20)
                                .background(ToastTheme.grayTint)
                                .clipShape(Circle())
                        }
                        .buttonStyle(.plain)
                        .help("关闭提醒")
                    }

                    // Crisp custom buttons (never dimmed in non-activating panels)
                    HStack(spacing: 8) {
                        Spacer(minLength: 0)
                        if ev.kind == "switch_resume" {
                            let resumeMsg = (ev.resumeMessage?.isEmpty == false) ? ev.resumeMessage! : "继续"
                            secondaryButton("切到 Codex") {
                                appState.openCodexApp(appName: ev.appName)
                                appState.dismissToast()
                            }
                            primaryAmberButton("复制「\(resumeMsg)」并切到 Codex") {
                                appState.copyResumeAndOpenCodex(message: resumeMsg, appName: ev.appName)
                            }
                        } else if ev.kind == "switch" {
                            secondaryButton("打开面板") {
                                appState.dismissToast()
                                appState.onOpenDashboard?()
                            }
                            primaryAmberButton("切到 Codex") {
                                appState.openCodexApp(appName: ev.appName)
                                appState.dismissToast()
                            }
                        } else {
                            secondaryButton("知道了") {
                                appState.dismissToast()
                            }
                            primaryInkButton("打开面板") {
                                appState.dismissToast()
                                appState.selectedSection = .accounts
                                appState.onOpenDashboard?()
                            }
                        }
                    }
                }
                .padding(.horizontal, 15)
                .padding(.top, 11)
                .padding(.bottom, 13)

                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        Rectangle().fill(ToastTheme.line)
                        Rectangle()
                            .fill(ev.accentColor.opacity(0.65))
                            .frame(width: geo.size.width * CGFloat(progress))
                    }
                }
                .frame(height: 2)
            }
            .frame(width: 376)
            .background(ToastTheme.surface)
            .overlay(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .stroke(ToastTheme.line, lineWidth: 1)
            )
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        } else {
            EmptyView()
        }
    }

    private func secondaryButton(_ title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 11.5, weight: .medium))
                .foregroundColor(ToastTheme.ink2)
                .padding(.horizontal, 11)
                .padding(.vertical, 5.5)
                .background(ToastTheme.surface2)
                .overlay(
                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                        .stroke(ToastTheme.line2, lineWidth: 1)
                )
                .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
        }
        .buttonStyle(.plain)
    }

    private func primaryAmberButton(_ title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 11.5, weight: .bold))
                .foregroundColor(ToastTheme.amberInk)
                .padding(.horizontal, 12)
                .padding(.vertical, 5.5)
                .background(ToastTheme.amberGradient)
                .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
        }
        .buttonStyle(.plain)
    }

    private func primaryInkButton(_ title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 11.5, weight: .semibold))
                .foregroundColor(ToastTheme.surface)
                .padding(.horizontal, 12)
                .padding(.vertical, 5.5)
                .background(ToastTheme.ink)
                .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
        }
        .buttonStyle(.plain)
    }
}
