// Which Swift waiting path returns early? Every line should report ~3 s. Before 2026-12-06 C-F (Swift concurrency) returned at once: the
// runtime converts deadlines to mach ticks at a fixed 125/3 while Lumenwing ticked in ns. Build: swift-driver --driver-mode=swiftc -sdk SDK FILE
import Foundation
import Dispatch
func wall() -> Double { Date().timeIntervalSince1970 }
setvbuf(stdout, nil, _IONBF, 0)
var t0 = wall()
let s = DispatchSemaphore(value: 0)
DispatchQueue.global().asyncAfter(deadline: .now() + 3) { s.signal() }
s.wait(); print("A DispatchQueue.global().asyncAfter 3 s -> \(wall() - t0)")
t0 = wall()
await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in DispatchQueue.global().asyncAfter(deadline: .now() + 3) { c.resume() } }
print("B continuation + asyncAfter 3 s -> \(wall() - t0)")
t0 = wall()
try await Task.detached { try await Task.sleep(nanoseconds: 3_000_000_000) }.value
print("C detached Task.sleep(nanoseconds:) 3 s -> \(wall() - t0)")
t0 = wall()
let clock = ContinuousClock(); let deadline = clock.now.advanced(by: .seconds(3))
try await clock.sleep(until: deadline, tolerance: nil)
print("D ContinuousClock.sleep(until:, tolerance: nil) -> \(wall() - t0), now past deadline by \(clock.now - deadline)")
t0 = wall()
try await Task.sleep(for: .seconds(3), tolerance: .seconds(1))
print("E Task.sleep with tolerance 1 s -> \(wall() - t0)")
t0 = wall()
do { try await Task.sleep(nanoseconds: 3_000_000_000); print("F Task.sleep main -> \(wall() - t0)") } catch { print("F threw \(error)") }
