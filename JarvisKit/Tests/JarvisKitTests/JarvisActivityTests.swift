import Foundation
import XCTest
@testable import JarvisKit

final class JarvisActivityTests: XCTestCase {
    @MainActor func testWritesEventsAndSnapshot() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        JarvisActivity.configure(app: "testapp", root: root)
        JarvisActivity.opened()
        JarvisActivity.opened()  // folded into the first
        JarvisActivity.log("thing.created", detail: String(repeating: "x", count: 500), counts: ["things": 3])
        JarvisActivity.synced()
        JarvisActivity.setCounts(["things": 4, "other": 1])
        JarvisActivity.flush()

        let dir = root.appendingPathComponent("activity/testapp")
        let files = try FileManager.default.contentsOfDirectory(atPath: dir.path)
        XCTAssertEqual(files.count, 1)
        let lines = try String(contentsOf: dir.appendingPathComponent(files[0]), encoding: .utf8)
            .split(separator: "\n")
        XCTAssertEqual(lines.count, 3)
        let events = try lines.map { try JSONSerialization.jsonObject(with: Data($0.utf8)) as! [String: Any] }
        XCTAssertEqual(events.map { $0["event"] as! String }, ["app.opened", "thing.created", "app.synced"])
        XCTAssertEqual((events[1]["detail"] as! String).count, 140)
        XCTAssertEqual(events[1]["app"] as? String, "testapp")
        XCTAssertEqual(events[1]["v"] as? Int, 1)

        let stateDir = root.appendingPathComponent("state/testapp")
        let stateFile = try FileManager.default.contentsOfDirectory(atPath: stateDir.path)[0]
        let snap = try JSONSerialization.jsonObject(
            with: Data(contentsOf: stateDir.appendingPathComponent(stateFile))) as! [String: Any]
        XCTAssertEqual(snap["counts"] as? [String: Int], ["things": 4, "other": 1])
        XCTAssertNotNil(snap["lastOpened"])
        XCTAssertNotNil(snap["lastSynced"])
        XCTAssertEqual(snap["lastEvent"] as? String, "app.synced")
    }

    @MainActor func testNoContainerIsSilent() {
        // Without the entitlement there's no ubiquity container; nothing should crash.
        JarvisActivity.configure(app: "nocontainer")
        JarvisActivity.log("x.y")
        JarvisActivity.flush()
    }
}
