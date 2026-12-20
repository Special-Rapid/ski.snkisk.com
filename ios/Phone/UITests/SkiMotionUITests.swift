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
    private func closeHistory(in app: XCUIApplication) {
        let dismiss = app.buttons["closeHistory"]
        XCTAssertTrue(dismiss.waitForExistence(timeout: 6))
        dismiss.tap()
        let hidden = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: dismiss)
        XCTAssertEqual(XCTWaiter.wait(for: [hidden], timeout: 6), .completed)
    }

    @MainActor
    private func checkPrivateNote(in app: XCUIApplication) {
        let edit = app.buttons["editNote"]
        XCTAssertTrue(edit.waitForExistence(timeout: 6))
        edit.tap()
        let title = app.textFields["noteTitle"]
        XCTAssertTrue(title.waitForExistence(timeout: 6))
        title.tap()
        title.typeText("123")
        let save = app.buttons["saveNote"]
        XCTAssertTrue(save.isEnabled)
        save.tap()
        let heading = app.staticTexts["noteHeading"]
        XCTAssertTrue(heading.waitForExistence(timeout: 6))
        XCTAssertEqual(heading.label, "123")
        edit.tap()
        XCTAssertTrue(title.waitForExistence(timeout: 6))
        XCTAssertEqual(title.value as? String, "123")
        title.tap()
        title.typeText("4")
        app.buttons["closeNote"].tap()
        let discard = app.alerts.buttons["変更を破棄"]
        XCTAssertTrue(discard.waitForExistence(timeout: 6))
        discard.tap()
        XCTAssertTrue(heading.waitForExistence(timeout: 6))
        XCTAssertEqual(heading.label, "123")
        edit.tap()
        let clear = app.buttons["clearNote"]
        XCTAssertTrue(clear.waitForExistence(timeout: 6))
        clear.tap()
        let remove = app.alerts.buttons["消去する"]
        XCTAssertTrue(remove.waitForExistence(timeout: 6))
        remove.tap()
        XCTAssertTrue(edit.waitForExistence(timeout: 6))
        XCTAssertFalse(heading.exists)
    }

    @MainActor
    func testNormalLaunchWithoutFixture() {
        let app = launch(synthetic: false)
        XCTAssertFalse(app.staticTexts["自動テスト用の合成データ"].exists)
        if !app.buttons["capture"].isEnabled {
            expectStatus("この端末では計測できません", in: app)
        }
        app.buttons["history"].tap()
        closeHistory(in: app)
    }

    @MainActor
    private func checkTrialBeforeRecording(in app: XCUIApplication) {
        app.buttons["openTrial"].tap()
        let run = app.buttons["runTrial"]
        XCTAssertTrue(run.waitForExistence(timeout: 6))
        run.tap()
        XCTAssertTrue(app.staticTexts["trialRunning"].waitForExistence(timeout: 4))
        XCTAssertTrue(app.staticTexts["trialResult"].waitForExistence(timeout: 12))
        XCTAssertTrue(app.staticTexts["trialHz"].waitForExistence(timeout: 6))
        let result = XCTAttachment(screenshot: app.screenshot())
        result.name = "5秒間のセンサー確認"
        result.lifetime = .keepAlways
        add(result)
        app.buttons["closeTrial"].tap()
        let hidden = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: run)
        XCTAssertEqual(XCTWaiter.wait(for: [hidden], timeout: 6), .completed)
        app.buttons["history"].tap()
        XCTAssertTrue(app.staticTexts["emptyHistory"].waitForExistence(timeout: 6))
        closeHistory(in: app)
    }

    @MainActor
    func testRecordStopAndInspectHistory() {
        let app = launch(synthetic: true)
        XCTAssertTrue(app.staticTexts["自動テスト用の合成データ"].exists)
        app.buttons["rate-100"].tap()
        XCTAssertTrue(app.buttons["rate-100"].isSelected)
        checkTrialBeforeRecording(in: app)
        let placement = app.buttons["placement"]
        placement.tap()
        app.buttons["position"].tap()
        let chest = app.buttons["胸"]
        XCTAssertTrue(chest.waitForExistence(timeout: 6))
        chest.tap()
        XCTAssertTrue((app.buttons["position"].value as? String)?.contains("胸") == true)
        placement.tap()
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app)
        XCTAssertFalse(placement.exists)
        XCTAssertFalse(app.descendants(matching: .any)["displayHeld"].exists)
        XCTAssertFalse(app.buttons["history"].isEnabled)
        app.buttons["capture"].tap()
        expectStatus("記録を保存しました", in: app)
        app.buttons["history"].tap()
        XCTAssertTrue(app.staticTexts["measuredRate"].waitForExistence(timeout: 6))
        XCTAssertTrue(app.staticTexts["savedPlacement"].label.contains("胸"))
        let recorded = app.staticTexts["recordingApp"].label
        XCTAssertTrue(recorded.contains("0.1.0") && recorded.contains("ビルド 1"))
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
        checkPrivateNote(in: app)
        let export = app.buttons["export"]
        XCTAssertTrue(export.waitForExistence(timeout: 6))
        export.tap()
        XCTAssertTrue(app.alerts.buttons["ZIPを作成"].waitForExistence(timeout: 6))
        app.alerts.buttons["キャンセル"].tap()
        XCTAssertTrue(export.isEnabled)
        closeHistory(in: app)
    }

    @MainActor
    func testAccelerationIsASeparateChoiceAndShare() {
        let app = launch(synthetic: true)
        let option = app.buttons["accelerationOption"]
        XCTAssertFalse(option.isSelected)
        option.tap()
        XCTAssertTrue(option.isSelected)
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app)
        let stream = app.staticTexts["accelerationLive"]
        let receiving = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label CONTAINS %@", "受信中"),
                                                 object: stream)
        XCTAssertEqual(XCTWaiter.wait(for: [receiving], timeout: 8), .completed)
        app.buttons["capture"].tap()
        expectStatus("記録を保存しました", in: app)
        XCTAssertTrue(option.waitForExistence(timeout: 5))
        XCTAssertFalse(option.isSelected)
        app.buttons["history"].tap()
        let extra = app.buttons["exportAcceleration"]
        XCTAssertTrue(extra.waitForExistence(timeout: 8))
        extra.tap()
        XCTAssertTrue(app.alerts["加速度だけのZIPを作成しますか？"].waitForExistence(timeout: 6))
        app.alerts.buttons["キャンセル"].tap()
        app.buttons["export"].tap()
        XCTAssertTrue(app.alerts["記録のZIPを作成しますか？"].waitForExistence(timeout: 6))
        app.alerts.buttons["キャンセル"].tap()
        closeHistory(in: app)
    }

    @MainActor
    func testRemoveOnlyAfterConfirmation() {
        let app = launch(synthetic: true)
        app.buttons["accelerationOption"].tap()
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app)
        let receiving = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label CONTAINS %@", "受信中"),
                                                 object: app.staticTexts["accelerationLive"])
        XCTAssertEqual(XCTWaiter.wait(for: [receiving], timeout: 8), .completed)
        app.buttons["capture"].tap()
        expectStatus("記録を保存しました", in: app)
        app.buttons["history"].tap()
        let inspect = app.buttons["inspectRecording"]
        XCTAssertTrue(inspect.waitForExistence(timeout: 8))
        if !inspect.isHittable { app.swipeUp() }
        inspect.tap()
        let confirm = app.buttons["confirmRemoval"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 6))
        XCTAssertTrue(app.staticTexts["removalSize"].exists)
        XCTAssertTrue(app.staticTexts["removalContents"].label.contains("追加の加速度"))
        let warning = XCTAttachment(screenshot: app.screenshot())
        warning.name = "記録の容量と削除の確認"
        warning.lifetime = .keepAlways
        add(warning)
        app.buttons["cancelRemoval"].tap()
        let hidden = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: confirm)
        XCTAssertEqual(XCTWaiter.wait(for: [hidden], timeout: 6), .completed)
        XCTAssertTrue(app.buttons["exportAcceleration"].isEnabled)
        inspect.tap()
        XCTAssertTrue(confirm.waitForExistence(timeout: 6))
        confirm.tap()
        XCTAssertTrue(app.staticTexts["emptyHistory"].waitForExistence(timeout: 8))
        XCTAssertTrue(app.staticTexts["removalNotice"].waitForExistence(timeout: 6))
        XCTAssertFalse(inspect.exists)
        closeHistory(in: app)
        expectStatus("記録できます", in: app)
        app.buttons["history"].tap()
        XCTAssertTrue(app.staticTexts["emptyHistory"].waitForExistence(timeout: 6))
        closeHistory(in: app)
    }

    @MainActor
    func testLeavingTheAppInterruptsRecording() {
        let app = launch(synthetic: true)
        app.buttons["rate-25"].tap()
        let option = app.buttons["displayOption"]
        XCTAssertFalse(option.isSelected)
        option.tap()
        XCTAssertTrue(option.isSelected)
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app)
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "displayHeld")
            .firstMatch.waitForExistence(timeout: 6))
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
        XCTAssertTrue(option.waitForExistence(timeout: 6))
        XCTAssertFalse(option.isSelected)
        XCTAssertFalse(app.descendants(matching: .any)["displayHeld"].exists)
        XCTAssertTrue(app.buttons["history"].isEnabled)
        app.buttons["history"].tap()
        XCTAssertTrue(app.staticTexts[reason].waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["export"].isEnabled)
        closeHistory(in: app)
    }
}
#endif
