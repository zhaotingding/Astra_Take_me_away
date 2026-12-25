import AppKit
import ApplicationServices
import Darwin
import Foundation

// Native macOS window & Accessibility collector for Astra Take Me Away.
// Speaks the exact line-delimited JSON protocol expected by RuntimeEngine.capture_loop().
// Never logs or persists chat text, credentials, or raw window dumps.

private let permissionNames: Set<String> = [
    "更改权限", "更改權限", "变更权限", "完全访问",
    "change permissions", "change permission mode", "full access", "default permissions"
]

private let modelPattern: NSRegularExpression = {
    let pattern = "^(?:(?:GPT|Codex)[ -]?\\d|o\\d(?:[- ]|$)|(?:select|change|choose) model\\b|(?:选择|切换|更改|選擇|切換)模型)"
    return try! NSRegularExpression(pattern: pattern, options: [.caseInsensitive])
}()

private let emptyDocTitlePattern: NSRegularExpression = {
    return try! NSRegularExpression(pattern: "^\\s*(Codex|ChatGPT)?\\s*$", options: [.caseInsensitive])
}()

private let rowRoles: Set<String> = [
    "AXButton", "AXPopUpButton", "AXComboBox", "AXCheckBox", "AXLink",
    "AXTextField", "AXRadioButton", "AXStaticText", "AXMenuButton",
    "AXMenuItem", "AXImage", "AXProgressIndicator", "AXSlider"
]

private struct CGWinEntry {
    let hwnd: Int
    let pid: Int
    let bounds: CGRect
    let title: String
    let onScreen: Bool
}

private func isCodexApp(_ app: NSRunningApplication, ownerPid: Int32, selfPid: Int32) -> Bool {
    let pid = app.processIdentifier
    if pid <= 0 || pid == ownerPid || pid == selfPid { return false }
    if let bundleId = app.bundleIdentifier?.lowercased() {
        if bundleId == "com.openai.codex" || bundleId.hasPrefix("com.openai.codex.") {
            return true
        }
    }
    if let bundleName = app.bundleURL?.lastPathComponent.lowercased(), bundleName == "codex.app" {
        return true
    }
    if let exeName = app.executableURL?.lastPathComponent.lowercased(),
       exeName == "codex",
       app.bundleURL?.pathExtension.lowercased() == "app" {
        return true
    }
    return false
}

private func axString(_ element: AXUIElement, _ attr: String) -> String? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, attr as CFString, &value) == .success,
          let unwrapped = value else { return nil }
    if let s = unwrapped as? String { return s }
    return nil
}

private func axBool(_ element: AXUIElement, _ attr: String) -> Bool? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, attr as CFString, &value) == .success,
          let unwrapped = value else { return nil }
    if let b = unwrapped as? Bool { return b }
    if let n = unwrapped as? NSNumber { return n.boolValue }
    return nil
}

private func axRect(_ element: AXUIElement) -> CGRect? {
    var posRef: CFTypeRef?
    var sizeRef: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, kAXPositionAttribute as CFString, &posRef) == .success,
          AXUIElementCopyAttributeValue(element, kAXSizeAttribute as CFString, &sizeRef) == .success,
          let pVal = posRef, let sVal = sizeRef,
          CFGetTypeID(pVal) == AXValueGetTypeID(),
          CFGetTypeID(sVal) == AXValueGetTypeID() else {
        return nil
    }
    var pt = CGPoint.zero
    var sz = CGSize.zero
    guard AXValueGetValue(pVal as! AXValue, .cgPoint, &pt),
          AXValueGetValue(sVal as! AXValue, .cgSize, &sz) else {
        return nil
    }
    return CGRect(origin: pt, size: sz)
}

private func axChildren(_ element: AXUIElement) -> [AXUIElement] {
    var value: CFTypeRef?
    if AXUIElementCopyAttributeValue(element, kAXChildrenAttribute as CFString, &value) == .success,
       let arr = value as? [AXUIElement] {
        return arr
    }
    return []
}

private func axParent(_ element: AXUIElement) -> AXUIElement? {
    var value: CFTypeRef?
    if AXUIElementCopyAttributeValue(element, kAXParentAttribute as CFString, &value) == .success,
       let parent = value, CFGetTypeID(parent) == AXUIElementGetTypeID() {
        return (parent as! AXUIElement)
    }
    return nil
}

private func elementLabel(_ element: AXUIElement) -> String {
    for attr in [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute] {
        if let text = axString(element, attr), !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return text
        }
    }
    return ""
}

private func regexMatches(_ regex: NSRegularExpression, _ text: String) -> Bool {
    let range = NSRange(text.startIndex..<text.endIndex, in: text)
    return regex.firstMatch(in: text, options: [], range: range) != nil
}

private func workingAreaForWindow(_ rect: CGRect) -> [Int] {
    let screens = NSScreen.screens
    guard let primary = screens.first else {
        return [Int(rect.minX), Int(rect.minY), Int(rect.maxX), Int(rect.maxY)]
    }
    let primaryHeight = primary.frame.height
    // Convert top-left CG center into bottom-left AppKit coordinates for screen lookup.
    let centerCG = CGPoint(x: rect.midX, y: rect.midY)
    let centerCocoa = CGPoint(x: centerCG.x, y: primaryHeight - centerCG.y)
    let matched = screens.first(where: { $0.frame.contains(centerCocoa) }) ?? NSScreen.main ?? primary
    let vf = matched.visibleFrame
    let left = Int( vf.minX.rounded() )
    let top = Int( (primaryHeight - vf.maxY).rounded() )
    let right = Int( vf.maxX.rounded() )
    let bottom = Int( (primaryHeight - vf.minY).rounded() )
    return [left, top, right, bottom]
}

private func pointUncovered(point: CGPoint, allowedHwnd: Int, ownerPid: Int32, onScreen: [CGWinEntry]) -> Bool {
    // onScreen comes from CGWindowListCopyWindowInfo in front-to-back Z-order.
    for win in onScreen {
        if win.bounds.width < 40 || win.bounds.height < 30 { continue }
        if win.bounds.contains(point) {
            return win.hwnd == allowedHwnd || (ownerPid > 0 && win.pid == Int(ownerPid))
        }
    }
    return false
}

private func collectTree(
    root: AXUIElement,
    winRect: CGRect,
    hwnd: Int,
    needText: Bool,
    needComposer: Bool
) -> (docTitle: String, text: String, headers: [String], headerKeys: [String], controls: [[String: Any]]) {
    var docTitle = ""
    var names: [String] = []
    var headers: [String] = []
    var headerKeys: [String] = []
    var bestPermElem: AXUIElement?
    var bestPermRect = CGRect.zero

    var queue: [AXUIElement] = [root]
    var head = 0
    let maxNodes = 2500

    while head < queue.count && head < maxNodes {
        let node = queue[head]
        head += 1
        let role = axString(node, kAXRoleAttribute) ?? ""

        if docTitle.isEmpty && role == "AXWebArea", let b = axRect(node) {
            if b.width >= winRect.width * 0.8 && b.height >= winRect.height * 0.75 {
                docTitle = axString(node, kAXTitleAttribute) ?? axString(node, kAXDescriptionAttribute) ?? ""
            }
        }

        if needText && role == "AXStaticText" {
            let val = elementLabel(node)
            if !val.isEmpty, let b = axRect(node), b.width > 0, b.height > 0 {
                names.append(val)
                if b.minX >= winRect.minX + winRect.width * 0.16 &&
                   b.minX < winRect.minX + winRect.width * 0.84 &&
                   b.minY < winRect.minY + 145 {
                    headers.append(val)
                    headerKeys.append("\(hwnd).\(head).\(Int(b.minX)).\(Int(b.minY))")
                }
            }
        }

        if needComposer && (role == "AXButton" || role == "AXPopUpButton" || role == "AXMenuButton") {
            let name = elementLabel(node).trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if permissionNames.contains(name), let b = axRect(node), b.width > 0, b.height > 0 {
                if bestPermElem == nil || b.maxY > bestPermRect.maxY {
                    bestPermElem = node
                    bestPermRect = b
                }
            }
        }

        let children = axChildren(node)
        if !children.isEmpty {
            let remaining = maxNodes - queue.count
            if remaining > 0 {
                queue.append(contentsOf: children.prefix(remaining))
            }
        }
    }

    // Fallback second pass for text if docTitle turned out empty/generic on a basic frame.
    if !needText && regexMatches(emptyDocTitlePattern, docTitle) {
        var idx = 0
        while idx < queue.count {
            let node = queue[idx]
            idx += 1
            if (axString(node, kAXRoleAttribute) ?? "") == "AXStaticText" {
                let val = elementLabel(node)
                if !val.isEmpty, let b = axRect(node), b.width > 0, b.height > 0 {
                    names.append(val)
                    if b.minX >= winRect.minX + winRect.width * 0.16 &&
                       b.minX < winRect.minX + winRect.width * 0.84 &&
                       b.minY < winRect.minY + 145 {
                        headers.append(val)
                        headerKeys.append("\(hwnd).\(idx).\(Int(b.minX)).\(Int(b.minY))")
                    }
                }
            }
        }
    }

    var controls: [[String: Any]] = []
    if needComposer, let anchor = bestPermElem, let group = axParent(anchor) {
        var rowQueue: [AXUIElement] = [group]
        var rHead = 0
        while rHead < rowQueue.count && rHead < 300 {
            let el = rowQueue[rHead]
            rHead += 1
            let role = axString(el, kAXRoleAttribute) ?? ""
            if rowRoles.contains(role), let b = axRect(el),
               b.width > 0, b.height > 0,
               b.maxY > bestPermRect.minY, b.minY < bestPermRect.maxY {
                var tag = "occupied"
                if role == "AXButton" || role == "AXPopUpButton" || role == "AXComboBox" || role == "AXMenuButton" {
                    let label = elementLabel(el).trimmingCharacters(in: .whitespacesAndNewlines)
                    if permissionNames.contains(label.lowercased()) {
                        tag = "permission"
                    } else if regexMatches(modelPattern, label) {
                        tag = "model"
                    }
                }
                controls.append([
                    "role": tag,
                    "bounds": [
                        Int(b.minX.rounded()),
                        Int(b.minY.rounded()),
                        Int(b.maxX.rounded()),
                        Int(b.maxY.rounded())
                    ]
                ])
            }
            let ch = axChildren(el)
            if !ch.isEmpty && rowQueue.count < 300 {
                rowQueue.append(contentsOf: ch.prefix(300 - rowQueue.count))
            }
        }
    }

    var joined = names.joined(separator: "\n")
    if joined.count > 200_000 {
        joined = String(joined.suffix(200_000))
    }
    return (docTitle, joined, headers, headerKeys, controls)
}

private func parseCGWindows(options: CGWindowListOption) -> [CGWinEntry] {
    guard let info = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else {
        return []
    }
    var result: [CGWinEntry] = []
    for row in info {
        guard let layer = row[kCGWindowLayer as String] as? Int, layer == 0,
              let hwnd = row[kCGWindowNumber as String] as? Int,
              let pid = row[kCGWindowOwnerPID as String] as? Int,
              let boundsDict = row[kCGWindowBounds as String] as? NSDictionary else {
            continue
        }
        var rect = CGRect.zero
        guard CGRectMakeWithDictionaryRepresentation(boundsDict, &rect) else { continue }
        let title = (row[kCGWindowName as String] as? String) ?? ""
        let onScreen = (row[kCGWindowIsOnscreen as String] as? Bool) ?? false
        result.append(CGWinEntry(hwnd: hwnd, pid: pid, bounds: rect, title: title, onScreen: onScreen))
    }
    return result
}

private func ownerAlive(_ ownerPid: Int32) -> Bool {
    if ownerPid <= 0 { return true }
    if kill(ownerPid, 0) == 0 { return true }
    return errno != ESRCH
}

private func runLoop(ownerPid: Int32) -> Int32 {
    let selfPid = ProcessInfo.processInfo.processIdentifier
    var deep = false
    var composer = true
    var idle = 0

    while ownerAlive(ownerPid) {
        var payload: [String: Any] = [:]
        autoreleasepool {
            let apps = NSWorkspace.shared.runningApplications
            let codexPids = Set(apps.filter { isCodexApp($0, ownerPid: ownerPid, selfPid: selfPid) }
                .map { Int($0.processIdentifier) })

            let frontApp = NSWorkspace.shared.frontmostApplication
            let frontPid = Int(frontApp?.processIdentifier ?? 0)

            let onScreen = parseCGWindows(options: [.optionOnScreenOnly, .excludeDesktopElements])
            let allWindows = parseCGWindows(options: [.optionAll])

            let foregroundHwnd = onScreen.first(where: {
                $0.pid == frontPid && $0.bounds.width >= 80 && $0.bounds.height >= 40
            })?.hwnd ?? 0

            let cgCodexAll = allWindows.filter {
                codexPids.contains($0.pid) && $0.bounds.width >= 200 && $0.bounds.height >= 120
            }
            let cgCodexOnScreen = onScreen.filter {
                codexPids.contains($0.pid) && $0.bounds.width >= 200 && $0.bounds.height >= 120
            }

            if !AXIsProcessTrusted() {
                let targets = cgCodexAll.count
                let minimized = max(0, targets - cgCodexOnScreen.count)
                payload = [
                    "at": Int64((Date().timeIntervalSince1970 * 1000.0).rounded()),
                    "foreground_hwnd": foregroundHwnd,
                    "foreground_pid": frontPid,
                    "targets": targets,
                    "minimized": minimized,
                    "failures": ["accessibility_denied"],
                    "frames": []
                ]
                idle = 1
                return
            }

            var targets = 0
            var minimized = 0
            var failures: [String] = []
            var visibleWindows: [(pid: Int, hwnd: Int, element: AXUIElement, rect: CGRect, title: String)] = []

            for pid in codexPids.sorted() {
                let appElem = AXUIElementCreateApplication(pid_t(pid))
                var winsRef: CFTypeRef?
                let err = AXUIElementCopyAttributeValue(appElem, kAXWindowsAttribute as CFString, &winsRef)
                if err == .apiDisabled {
                    failures.append("accessibility_denied")
                    continue
                }
                if err != .success {
                    if cgCodexOnScreen.contains(where: { $0.pid == pid }) {
                        failures.append("uia")
                    }
                    continue
                }
                let axWindows = (winsRef as? [AXUIElement]) ?? []
                var usedHwnds = Set<Int>()
                let pidCG = cgCodexOnScreen.filter { $0.pid == pid }

                for (index, win) in axWindows.enumerated() {
                    let subrole = axString(win, kAXSubroleAttribute) ?? ""
                    let isMin = axBool(win, kAXMinimizedAttribute) ?? false
                    let rect = axRect(win) ?? .zero
                    if !isMin && (rect.width < 200 || rect.height < 120) {
                        continue
                    }
                    if !subrole.isEmpty && subrole != (kAXStandardWindowSubrole as String) && subrole != "AXDialog" {
                        continue
                    }
                    targets += 1
                    if isMin {
                        minimized += 1
                        continue
                    }
                    var matchedHwnd: Int? = nil
                    for cg in pidCG where !usedHwnds.contains(cg.hwnd) {
                        if abs(cg.bounds.minX - rect.minX) <= 6 &&
                           abs(cg.bounds.minY - rect.minY) <= 6 &&
                           abs(cg.bounds.width - rect.width) <= 12 &&
                           abs(cg.bounds.height - rect.height) <= 12 {
                            matchedHwnd = cg.hwnd
                            break
                        }
                    }
                    if matchedHwnd == nil, let fallback = pidCG.first(where: { !usedHwnds.contains($0.hwnd) }) {
                        matchedHwnd = fallback.hwnd
                    }
                    let hwnd = matchedHwnd ?? (pid * 100_000 + index + 1)
                    usedHwnds.insert(hwnd)
                    let title = axString(win, kAXTitleAttribute) ?? "Codex"
                    visibleWindows.append((pid: pid, hwnd: hwnd, element: win, rect: rect, title: title))
                }
            }

            let single = visibleWindows.count == 1
            var frames: [[String: Any]] = []

            for item in visibleWindows {
                var active = (item.hwnd == foregroundHwnd) || (ownerPid > 0 && frontPid == Int(ownerPid))
                if !active && single {
                    let probe = CGPoint(
                        x: item.rect.midX,
                        y: item.rect.minY + max(20.0, item.rect.height - 56.0)
                    )
                    active = pointUncovered(point: probe, allowedHwnd: item.hwnd, ownerPid: ownerPid, onScreen: onScreen)
                }

                var docTitle = ""
                var bodyText = ""
                var headers: [String] = []
                var headerKeys: [String] = []
                var controls: [[String: Any]] = []

                if active || single {
                    let collected = collectTree(
                        root: item.element,
                        winRect: item.rect,
                        hwnd: item.hwnd,
                        needText: active && deep,
                        needComposer: active && composer
                    )
                    docTitle = collected.docTitle
                    if active {
                        bodyText = collected.text
                        headers = collected.headers
                        headerKeys = collected.headerKeys
                        controls = collected.controls
                    }
                }

                let work = workingAreaForWindow(item.rect)
                frames.append([
                    "hwnd": item.hwnd,
                    "pid": item.pid,
                    "title": item.title,
                    "document_title": docTitle,
                    "text": bodyText,
                    "headers": headers,
                    "header_keys": headerKeys,
                    "composer_controls": controls,
                    "lightweight": !active,
                    "is_codex": true,
                    "work": work,
                    "x": Int(item.rect.minX.rounded()),
                    "y": Int(item.rect.minY.rounded()),
                    "width": Int(item.rect.width.rounded()),
                    "height": Int(item.rect.height.rounded())
                ])
            }

            idle = visibleWindows.isEmpty ? (idle + 1) : 0
            payload = [
                "at": Int64((Date().timeIntervalSince1970 * 1000.0).rounded()),
                "foreground_hwnd": foregroundHwnd,
                "foreground_pid": frontPid,
                "targets": targets,
                "minimized": minimized,
                "failures": failures,
                "frames": frames
            ]
        }

        if let data = try? JSONSerialization.data(withJSONObject: payload, options: []),
           let line = String(data: data, encoding: .utf8) {
            FileHandle.standardOutput.write((line + "\n").data(using: .utf8)!)
            fflush(stdout)
        }

        guard let mode = readLine() else {
            return 0
        }
        if !ownerAlive(ownerPid) {
            return 0
        }
        deep = mode.contains("deep")
        composer = mode.contains("composer")
        let delayMs = (idle >= 8) ? 1500 : 650
        usleep(useconds_t(delayMs * 1000))
    }
    return 0
}

let args = CommandLine.arguments
guard args.count == 2, let owner = Int32(args[1]), owner >= 0 else {
    exit(2)
}
exit(runLoop(ownerPid: owner))
