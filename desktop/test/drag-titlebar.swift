// Opt-in native input for window-frame.mjs. All hit tests and events belong to its test window.
import AppKit
import ApplicationServices
import Foundation

func stop(_ reason: String) -> Never {
  FileHandle.standardError.write(Data((reason + "\n").utf8))
  exit(1)
}

guard CommandLine.arguments.count == 7,
  let pid = Int32(CommandLine.arguments[1]),
  let win = UInt32(CommandLine.arguments[2]),
  let x = Double(CommandLine.arguments[3]), let y = Double(CommandLine.arguments[4]),
  let dx = Double(CommandLine.arguments[5]), let dy = Double(CommandLine.arguments[6])
else {
  stop("Expected test PID, window ID, initial point and drag distance.")
}
guard CGPreflightPostEventAccess(), AXIsProcessTrusted() else {
  stop("macOS mouse input and Accessibility permission are required for this optional check.")
}
let source = CGEventSource(stateID: .hidSystemState)
let system = AXUIElementCreateSystemWide()
let point = CGPoint(x: x, y: y)
func isTestWindow(_ point: CGPoint) -> Bool {
  var hit: AXUIElement?
  var owner: pid_t = 0
  guard AXUIElementCopyElementAtPosition(system, Float(point.x), Float(point.y), &hit) == .success,
    let hit, AXUIElementGetPid(hit, &owner) == .success, owner == pid
  else { return false }
  let visible =
    CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], 0)
    as? [[String: Any]] ?? []
  for window in visible {
    guard let number = window[kCGWindowNumber as String] as? UInt32,
      window[kCGWindowLayer as String] as? Int == 0 || number == win,
      let bounds = window[kCGWindowBounds as String] as? NSDictionary,
      let rect = CGRect(dictionaryRepresentation: bounds), rect.contains(point)
    else { continue }
    return number == win
  }
  return false
}
func mouse(_ kind: CGEventType, _ location: CGPoint, _ dx: Double = 0, _ dy: Double = 0) {
  guard
    let event = CGEvent(
      mouseEventSource: source, mouseType: kind, mouseCursorPosition: location, mouseButton: .left)
  else { stop("Could not create a native pointer event.") }
  event.setIntegerValueField(.mouseEventWindowUnderMousePointer, value: Int64(win))
  event.setIntegerValueField(
    .mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value: Int64(win))
  event.setIntegerValueField(.mouseEventClickState, value: 1)
  event.setDoubleValueField(.mouseEventDeltaX, value: dx)
  event.setDoubleValueField(.mouseEventDeltaY, value: dy)
  // WindowServer performs non-client dragging. The hit-tested test window captures the
  // button press, subsequent drag events and release. postToPid bypasses WindowServer.
  event.post(tap: .cghidEventTap)
}
guard isTestWindow(point) else {
  stop("The title bar of the test window is covered. No mouse input was sent.")
}
let original = CGEvent(source: nil)?.location
CGWarpMouseCursorPosition(point)
guard isTestWindow(point) else { stop("The test window lost focus before the mouse press.") }
mouse(.leftMouseDown, point)
Thread.sleep(forTimeInterval: 0.12)
for step in 1...8 {
  let t = Double(step) / 8
  mouse(.leftMouseDragged, CGPoint(x: x + dx * t, y: y + dy * t), dx / 8, dy / 8)
  Thread.sleep(forTimeInterval: 0.04)
}
mouse(.leftMouseUp, CGPoint(x: x + dx, y: y + dy))
if let original { CGWarpMouseCursorPosition(original) }
