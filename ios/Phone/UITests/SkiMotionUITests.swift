#if targetEnvironment(simulator)
import XCTest

final class SkiMotionUITests: XCTestCase {
    @MainActor
    private func launch(synthetic: Bool) -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(ja)", "-AppleLocale", "ja_JP"]
        if synthetic { app.launchArguments.append("-ski-synthetic-fixture") }
        app.launch()
        XCTAssertTrue(app.buttons["capture"].waitForExistence(timeout: 15))
        return app
    }

    @MainActor
    private func expectStatus(_ title: String, in app: XCUIApplication) {
        let value = app.descendants(matching: .any).matching(identifier: "status").firstMatch
        let matches = NSPredicate(format: "label CONTAINS %@", title)
        let ready = XCTNSPredicateExpectation(predicate: matches, object: value)
        XCTAssertEqual(XCTWaiter.wait(for: [ready], timeout: 12), .completed, app.debugDescription)
        let image = XCTAttachment(screenshot: app.screenshot())
        image.name = title
        image.lifetime = .keepAlways
        add(image)
    }

    @MainActor
    func testNormalLaunchWithoutFixture() {
        let app = launch(synthetic: false)
        XCTAssertFalse(app.staticTexts["自動テスト用の合成データ"].exists)
        if !app.buttons["capture"].isEnabled {
            expectStatus("この端末では計測できません", in: app)
        }
        app.buttons["history"].tap()
        XCTAssertTrue(app.buttons["closeHistory"].waitForExistence(timeout: 6))
        app.buttons["closeHistory"].tap()
    }

    @MainActor
    func testRecordStopAndInspectHistory() {
        let app = launch(synthetic: true)
        XCTAssertTrue(app.staticTexts["自動テスト用の合成データ"].exists)
        app.buttons["rate-100"].tap()
        XCTAssertTrue(app.buttons["rate-100"].isSelected)
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app)
        XCTAssertFalse(app.buttons["history"].isEnabled)
        app.buttons["capture"].tap()
        expectStatus("記録を保存しました", in: app)
        app.buttons["history"].tap()
        XCTAssertTrue(app.staticTexts["measuredRate"].waitForExistence(timeout: 6))
        let timing = app.buttons["timing"]
        XCTAssertTrue(timing.isEnabled)
        timing.tap()
        XCTAssertTrue(app.staticTexts["timingDetails"].waitForExistence(timeout: 6))
        let details = XCTAttachment(screenshot: app.screenshot())
        details.name = "記録品質"
        details.lifetime = .keepAlways
        add(details)
        timing.tap()
        let hidden = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"),
                                                object: app.staticTexts["timingDetails"])
        XCTAssertEqual(XCTWaiter.wait(for: [hidden], timeout: 6), .completed)
        let export = app.buttons["export"]
        XCTAssertTrue(export.waitForExistence(timeout: 6))
        export.tap()
        XCTAssertTrue(app.alerts.buttons["ZIPを作成"].waitForExistence(timeout: 6))
        app.alerts.buttons["キャンセル"].tap()
        XCTAssertTrue(export.isEnabled)
        app.buttons["closeHistory"].tap()
    }

    @MainActor
    func testLeavingTheAppInterruptsRecording() {
        let app = launch(synthetic: true)
        app.buttons["rate-25"].tap()
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app)
        // Switch to another foreground app without depending on a particular
        // background/suspension state or changing any simulator settings.
        let settings = XCUIApplication(bundleIdentifier: "com.apple.Preferences")
        settings.activate()
        XCTAssertTrue(settings.wait(for: .runningForeground, timeout: 20))
        XCTAssertTrue(settings.windows.firstMatch.waitForExistence(timeout: 10))
        // XCTest can report both applications as runningForeground. Check
        // the interruption in the app and the saved log after coming back.
        print("Simulator switch, settings state", settings.state.rawValue, "recorder state", app.state.rawValue)
        app.activate()
        let reason = "画面を離れたため中断しました"
        expectStatus(reason, in: app)
        XCTAssertTrue(app.buttons["history"].isEnabled)
        app.buttons["history"].tap()
        XCTAssertTrue(app.staticTexts[reason].waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["export"].isEnabled)
    }
}
#endif
