#if targetEnvironment(simulator)
import XCTest

private extension XCUIElement {
    var readyForTap: Bool { exists && isEnabled && isHittable }
}

final class SkiMotionUITests: XCTestCase {
    @MainActor
    private func launch(synthetic: Bool, large: Bool = false, recovery: Bool = false,
                        travelError: Bool = false, busy: Bool = false) -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(ja)", "-AppleLocale", "ja_JP"]
        if synthetic { app.launchArguments.append("-ski-synthetic-fixture") }
        if large { app.launchArguments.append("-ski-large-fixture") }
        if recovery { app.launchArguments.append("-ski-recovery-fixture") }
        if busy { app.launchArguments.append("-ski-busy-fixture") }
        if travelError { app.launchArguments.append("-ski-travel-error-fixture") }
        app.launch()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 8))
        XCTAssertTrue(app.buttons["capture"].waitForExistence(timeout: 15))
        return app
    }

    // Tap once. A delayed accessibility update must not trigger a second tap.
    @MainActor
    private func selectOption(_ option: XCUIElement, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertTrue(option.waitForExistence(timeout: 8), option.debugDescription, file: file, line: line)
        XCTAssertTrue(option.wait(for: \.isEnabled, toEqual: true, timeout: 8),
                      option.debugDescription, file: file, line: line)
        XCTAssertFalse(option.isSelected, option.debugDescription, file: file, line: line)
        option.tap()
        XCTAssertTrue(option.wait(for: \.isSelected, toEqual: true, timeout: 8),
                      option.debugDescription, file: file, line: line)
    }

    @MainActor
    private func expectStatus(_ title: String, in app: XCUIApplication, receiving: [String] = []) {
        // Query the final label and identifier together, including across view replacement at stop.
        let match = NSPredicate(format: "identifier == %@ AND label CONTAINS %@", "status", title)
        let status = app.descendants(matching: .any).matching(match).firstMatch
        XCTAssertTrue(status.waitForExistence(timeout: 20), app.debugDescription)
        // Check delivery before waiting for screenshot collection on a busy simulator.
        for key in receiving { expectSensor(key + "Live", text: "受信中", in: app) }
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
    private func checkReportedInterval(in app: XCUIApplication) {
        let open = app.buttons["editIntervals"]
        XCTAssertTrue(open.waitForExistence(timeout: 10))
        open.tap()
        let addInterval = app.buttons["addInterval"]
        XCTAssertTrue(addInterval.waitForExistence(timeout: 10))
        addInterval.tap()
        let menu = app.buttons["intervalStartMark"]
        XCTAssertTrue(menu.waitForExistence(timeout: 10))
        menu.tap()
        let choice = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "目印 1")).firstMatch
        XCTAssertTrue(choice.waitForExistence(timeout: 10))
        choice.tap()
        let start = app.textFields["intervalStart"]
        let changed = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value != '0'"), object: start)
        XCTAssertEqual(XCTWaiter.wait(for: [changed], timeout: 10), .completed)
        let image = XCTAttachment(screenshot: app.screenshot())
        image.name = "目印から区間を指定"
        image.lifetime = .keepAlways
        add(image)
        app.buttons["saveInterval"].tap()
        XCTAssertTrue(app.staticTexts["interval-1"].waitForExistence(timeout: 10))
        let close = app.buttons["closeIntervals"]
        close.tap()
        let hidden = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: close)
        XCTAssertEqual(XCTWaiter.wait(for: [hidden], timeout: 10), .completed)
        let review = app.buttons["reviewReports"]
        XCTAssertTrue(review.waitForExistence(timeout: 10))
        review.tap()
        XCTAssertTrue(app.staticTexts["reportExclusions"].waitForExistence(timeout: 10))
        let cancel = app.buttons["cancelReports"]
        XCTAssertTrue(cancel.waitForExistence(timeout: 10))
        let preview = XCTAttachment(screenshot: app.screenshot())
        preview.name = "区間付き共有の確認"
        preview.lifetime = .keepAlways
        add(preview)
        cancel.tap()
        XCTAssertTrue(review.waitForExistence(timeout: 10))
    }

    @MainActor
    private func checkPrivateNote(in app: XCUIApplication) {
        let edit = app.buttons["editNote"]
        XCTAssertTrue(edit.waitForExistence(timeout: 6))
        edit.tap()
        let title = app.textFields["noteTitle"]
        XCTAssertTrue(title.waitForExistence(timeout: 6))
        let options = app.buttons["toggleConditions"]
        options.tap()
        let area = app.textFields["skiArea"]
        XCTAssertTrue(area.waitForExistence(timeout: 6))
        area.tap()
        area.typeText("456")
        title.tap()
        title.typeText("123")
        let save = app.buttons["saveNote"]
        XCTAssertTrue(save.isEnabled)
        save.tap()
        let heading = app.staticTexts["noteHeading"]
        XCTAssertTrue(heading.waitForExistence(timeout: 6))
        XCTAssertEqual(heading.label, "123")
        let flag = app.staticTexts["hasConditions"]
        XCTAssertTrue(flag.exists)
        XCTAssertFalse(app.staticTexts["456"].exists)
        edit.tap()
        XCTAssertTrue(title.waitForExistence(timeout: 6))
        XCTAssertEqual(title.value as? String, "123")
        options.tap()
        XCTAssertTrue(area.waitForExistence(timeout: 6))
        XCTAssertEqual(area.value as? String, "456")
        title.tap()
        title.typeText("4")
        let close = app.buttons["closeNote"]
        close.tap()
        let alert = app.alerts["変更を破棄しますか？"]
        let discard = alert.buttons["変更を破棄"]
        XCTAssertTrue(discard.wait(for: \.readyForTap, toEqual: true, timeout: 8))
        discard.tap()
        // The saved heading can still be visible to XCTest behind the alert and editor.
        XCTAssertTrue(alert.waitForNonExistence(timeout: 8))
        XCTAssertTrue(close.waitForNonExistence(timeout: 8))
        XCTAssertTrue(heading.waitForExistence(timeout: 6))
        XCTAssertEqual(heading.label, "123")
        XCTAssertTrue(edit.wait(for: \.isEnabled, toEqual: true, timeout: 8))
        edit.tap()
        XCTAssertTrue(title.waitForExistence(timeout: 6))
        XCTAssertEqual(title.value as? String, "123")
        let clear = app.buttons["clearNote"]
        XCTAssertTrue(clear.waitForExistence(timeout: 6))
        clear.tap()
        let remove = app.alerts.buttons["消去する"]
        XCTAssertTrue(remove.waitForExistence(timeout: 6))
        remove.tap()
        XCTAssertTrue(edit.waitForExistence(timeout: 6))
        XCTAssertFalse(heading.exists)
        XCTAssertFalse(flag.exists)
    }

    @MainActor
    func testPresetOnlyAppliesOnExplicitRecall() {
        let app = launch(synthetic: true)
        let open = app.buttons["editPreset"]
        let close = app.buttons["closePreset"]
        let low = app.buttons["rate-25"]
        let high = app.buttons["rate-100"]
        let sensor = app.buttons["accelerationOption"]
        selectOption(low)
        selectOption(sensor)
        open.tap()
        let save = app.buttons["savePreset"]
        XCTAssertTrue(save.waitForExistence(timeout: 8))
        save.tap()
        let confirm = app.alerts.buttons["保存する"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 6))
        confirm.tap()
        let saved = app.staticTexts["savedPreset"]
        XCTAssertTrue(saved.waitForExistence(timeout: 8))
        XCTAssertTrue(saved.label.contains("25 Hz"))
        close.tap()
        XCTAssertTrue(open.waitForExistence(timeout: 8))
        selectOption(high)
        XCTAssertTrue(sensor.isSelected)
        sensor.tap()
        XCTAssertTrue(sensor.wait(for: \.isSelected, toEqual: false, timeout: 8))
        open.tap()
        let recall = app.buttons["recallPreset"]
        XCTAssertTrue(recall.waitForExistence(timeout: 8))
        XCTAssertTrue(app.staticTexts["currentPreset"].label.contains("100 Hz"))
        let screenshot = XCTAttachment(screenshot: app.screenshot())
        screenshot.name = "保存した頻度と追加センサー"
        screenshot.lifetime = .keepAlways
        add(screenshot)
        recall.tap()
        let cancel = app.alerts.buttons["キャンセル"]
        XCTAssertTrue(cancel.waitForExistence(timeout: 6))
        cancel.tap()
        XCTAssertTrue(cancel.waitForNonExistence(timeout: 6))
        XCTAssertTrue(recall.waitForExistence(timeout: 6))
        XCTAssertTrue(app.staticTexts["currentPreset"].label.contains("100 Hz"))
        recall.tap()
        let use = app.alerts.buttons["使う"]
        XCTAssertTrue(use.waitForExistence(timeout: 6))
        use.tap()
        XCTAssertTrue(low.wait(for: \.isSelected, toEqual: true, timeout: 8))
        XCTAssertTrue(sensor.wait(for: \.isSelected, toEqual: true, timeout: 8))
        XCTAssertFalse(app.buttons["displayOption"].isSelected)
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
        // These two controls are visible without scrolling in the default-size fixture.
        let open = app.buttons["openTrial"]
        XCTAssertTrue(open.wait(for: \.readyForTap, toEqual: true, timeout: 6),
                      "Cannot open the sensor check\n\(app.debugDescription)")
        open.tap()
        let run = app.buttons["runTrial"]
        XCTAssertTrue(run.wait(for: \.readyForTap, toEqual: true, timeout: 6),
                      "Cannot start the sensor check\n\(app.debugDescription)")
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
    func testUnfinishedRecordingOffersReviewBeforeSharing() {
        let app = launch(synthetic: true, recovery: true)
        app.buttons["history"].tap()
        let action = app.buttons["attemptRecovery"]
        XCTAssertTrue(action.waitForExistence(timeout: 8))
        XCTAssertFalse(app.buttons["export"].exists)
        XCTAssertFalse(app.buttons["shareRecovery"].exists)
        action.tap()
        let count = app.staticTexts["recoveryFrames"]
        XCTAssertTrue(count.waitForExistence(timeout: 8))
        XCTAssertTrue(count.label.contains("128"))
        XCTAssertTrue(app.buttons["shareRecovery"].isEnabled)
        XCTAssertFalse(app.buttons["inspectRecording"].isEnabled)
        let image = XCTAttachment(screenshot: app.screenshot())
        image.name = "回収できた範囲"
        image.lifetime = .keepAlways
        add(image)
        app.buttons["discardRecovery"].tap()
        XCTAssertTrue(action.waitForExistence(timeout: 6))
        XCTAssertFalse(count.exists)
        XCTAssertTrue(app.buttons["inspectRecording"].isEnabled)
        closeHistory(in: app)
    }

    @MainActor
    func testBusyStoreRequiresAnotherTapToStart() {
        let app = launch(synthetic: true, large: true, busy: true)
        let capture = app.buttons["capture"]
        capture.tap()
        expectStatus("記録は始まっていません", in: app)
        let help = app.descendants(matching: .any)["retryRecording"]
        XCTAssertTrue(help.waitForExistence(timeout: 8))
        XCTAssertTrue(help.label.contains("もう一度記録を開始"))
        XCTAssertTrue(capture.wait(for: \.isHittable, toEqual: true, timeout: 8))
        capture.tap()
        expectStatus("記録中", in: app)
        XCTAssertFalse(help.exists)
        capture.tap()
        expectStatus("記録を保存しました", in: app)
    }

    @MainActor
    func testRecordStopAndInspectHistory() {
        let app = launch(synthetic: true)
        XCTAssertTrue(app.staticTexts["自動テスト用の合成データ"].exists)
        func expectEstimate(_ text: String) {
            let match = NSPredicate(format: "identifier == %@ AND label CONTAINS %@", "recordingEstimate", text)
            XCTAssertTrue(app.descendants(matching: .any).matching(match).firstMatch.waitForExistence(timeout: 8),
                          app.debugDescription)
        }
        expectEstimate("約362 MiB")
        selectOption(app.buttons["rate-100"])
        expectEstimate("約714 MiB")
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
        let deviceLive = app.descendants(matching: .any)["deviceLive"]
        XCTAssertTrue(deviceLive.waitForExistence(timeout: 6))
        XCTAssertTrue(deviceLive.label.contains("80%"))
        XCTAssertFalse(app.descendants(matching: .any)["displayHeld"].exists)
        XCTAssertFalse(app.buttons["history"].isEnabled)
        let mark = app.buttons["mark"]
        let enabled = XCTNSPredicateExpectation(predicate: NSPredicate(format: "enabled == true"), object: mark)
        XCTAssertEqual(XCTWaiter.wait(for: [enabled], timeout: 6), .completed)
        mark.tap()
        let saved = app.staticTexts["markerSaved"]
        XCTAssertTrue(saved.waitForExistence(timeout: 6))
        XCTAssertTrue(saved.label.contains("目印 1 件"))
        app.buttons["capture"].tap()
        expectStatus("記録を保存しました", in: app)
        app.buttons["history"].tap()
        XCTAssertTrue(app.staticTexts["measuredRate"].waitForExistence(timeout: 6))
        XCTAssertTrue(app.staticTexts["savedPlacement"].label.contains("胸"))
        let recorded = app.staticTexts["recordingApp"].label
        XCTAssertTrue(recorded.contains("0.1.0") && recorded.contains("ビルド 1"))
        let device = app.buttons["device"]
        XCTAssertTrue(device.waitForExistence(timeout: 6))
        device.tap()
        let deviceSummary = app.descendants(matching: .any)["deviceDetails"]
        XCTAssertTrue(deviceSummary.waitForExistence(timeout: 6))
        XCTAssertTrue(deviceSummary.label.contains("ZIPには含みません"))
        device.tap()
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
        let list = app.buttons["savedMarkers"]
        XCTAssertTrue(list.waitForExistence(timeout: 6))
        list.tap()
        XCTAssertTrue(app.staticTexts["marker-0"].waitForExistence(timeout: 6))
        list.tap()
        checkReportedInterval(in: app)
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
    private func expectSensor(_ identifier: String, text: String, in app: XCUIApplication) {
        let match = NSPredicate(format: "identifier == %@ AND label CONTAINS %@", identifier, text)
        XCTAssertTrue(app.staticTexts.matching(match).firstMatch.waitForExistence(timeout: 15), app.debugDescription)
    }

    @MainActor
    private func openSensorHistory(in app: XCUIApplication) {
        app.buttons["history"].tap()
        // Distinguish sheet presentation from the subsequent asynchronous history read.
        XCTAssertTrue(app.buttons["closeHistory"].waitForExistence(timeout: 15), app.debugDescription)
        XCTAssertTrue(app.buttons["export"].waitForExistence(timeout: 15), app.debugDescription)
    }

    @MainActor
    func testTravelRequiresSelectionAfterPermission() {
        checkTravelSharing(interrupted: false)
    }

    @MainActor
    func testTravelInterruptionKeepsReasonInHistory() {
        checkTravelSharing(interrupted: true)
    }

    @MainActor
    private func checkTravelSharing(interrupted: Bool) {
        let app = launch(synthetic: true, large: true, travelError: interrupted)
        let permission = app.buttons["travelAccess"]
        XCTAssertTrue(permission.waitForExistence(timeout: 8))
        permission.tap()
        let option = app.buttons["travelOption"]
        selectOption(option)
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app)
        expectSensor("travelLive", text: interrupted ? "測位エラー" : "測定中", in: app)
        app.buttons["capture"].tap()
        expectStatus("記録を保存しました", in: app)
        expectSensor("travelResult", text: interrupted ? "測位エラー" : "保存しました", in: app)
        XCTAssertTrue(option.waitForExistence(timeout: 8))
        XCTAssertFalse(option.isSelected)
        openSensorHistory(in: app)
        let details = app.descendants(matching: .any)["travelDetails"]
        XCTAssertTrue(details.waitForExistence(timeout: 8), app.debugDescription)
        XCTAssertTrue(details.label.contains("速度 1 件") && details.label.contains("進行方向 0 件"), details.label)
        XCTAssertEqual(details.label.contains("測位エラー"), interrupted)
        let dedicated = app.buttons["exportTravel"]
        XCTAssertTrue(dedicated.waitForExistence(timeout: 8), app.debugDescription)
        dedicated.tap()
        let travel = app.alerts["速度と進行方向だけを共有しますか？"]
        XCTAssertTrue(travel.waitForExistence(timeout: 8))
        let scope = NSPredicate(format: "label CONTAINS %@", "移動の様子")
        XCTAssertTrue(travel.staticTexts.matching(scope).firstMatch.exists)
        let warning = NSPredicate(format: "label CONTAINS %@", "停止理由は共有しません")
        XCTAssertEqual(travel.staticTexts.matching(warning).firstMatch.exists, interrupted)
        let cause = NSPredicate(format: "label CONTAINS %@", "測位エラー")
        XCTAssertFalse(travel.staticTexts.matching(cause).firstMatch.exists)
        travel.buttons["キャンセル"].tap()
        app.buttons["export"].tap()
        let normal = app.alerts["記録のZIPを作成しますか？"]
        XCTAssertTrue(normal.waitForExistence(timeout: 8))
        XCTAssertFalse(normal.staticTexts.matching(scope).firstMatch.exists)
        normal.buttons["キャンセル"].tap()
    }

    @MainActor
    func testAccelerationIsASeparateChoiceAndShare() throws {
        let app = launch(synthetic: true)
        let identifier = "accelerationOption"
        let target = app.buttons[identifier]
        let page = app.scrollViews.firstMatch
        XCTAssertTrue(page.waitForExistence(timeout: 8))
        // The capture button can exist below the fold. Check the visible header before scrolling.
        let screen = app.frame
        let viewport = page.frame.intersection(screen)
        XCTAssertFalse(viewport.isEmpty, app.debugDescription)
        let history = page.buttons["history"]
        XCTAssertTrue(history.waitForExistence(timeout: 8), app.debugDescription)
        let header = try history.snapshot()
        print("Initial history button: frame=\(header.frame) viewport=\(viewport)")
        XCTAssertTrue(header.isEnabled && !header.frame.isEmpty && viewport.contains(header.frame))
        XCTAssertTrue(target.waitForExistence(timeout: 8), app.debugDescription)
        // Keep the control away from either edge. Hold the drag at its destination to avoid a fling.
        let interior = viewport.insetBy(dx: 0, dy: viewport.height / 6)
        let center = app.coordinate(withNormalizedOffset: CGVector(
            dx: (viewport.midX - screen.minX) / screen.width,
            dy: (viewport.midY - screen.minY) / screen.height))
        for _ in 0..<3 {
            let frame = target.frame
            if !frame.isEmpty && interior.contains(frame) { break }
            let limit = viewport.height * 0.6
            let travel = frame.isEmpty ? -limit : min(limit, max(-limit, viewport.midY - frame.midY))
            // A short press could select a control. Let the containment assertion diagnose an unusable frame.
            guard abs(travel) >= 44 else { break }
            let start = center.withOffset(CGVector(dx: 0, dy: -travel / 2))
            let end = center.withOffset(CGVector(dx: 0, dy: travel / 2))
            print("Position acceleration option: frame=\(frame) drag=\(travel)")
            start.press(forDuration: 0.05, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.25)
        }
        // Resolve the button again within the scrolled page before asking for a hit point.
        let option = page.buttons[identifier]
        let current = try option.snapshot()
        let visible = current.frame
        print("Check acceleration option: frame=\(visible) viewport=\(viewport)")
        XCTAssertEqual(current.identifier, identifier)
        XCTAssertTrue(current.isEnabled)
        XCTAssertFalse(visible.isEmpty)
        XCTAssertTrue(interior.contains(visible), option.debugDescription)
        let beforeTap = XCTAttachment(screenshot: app.screenshot())
        beforeTap.name = "加速度を選択する前の画面"
        beforeTap.lifetime = .deleteOnSuccess
        add(beforeTap)
        XCTAssertEqual(page.frame.intersection(app.frame), viewport, app.debugDescription)
        XCTAssertEqual(option.frame, visible, option.debugDescription)
        print("Check acceleration hit point")
        XCTAssertTrue(option.wait(for: \.readyForTap, toEqual: true, timeout: 8), app.debugDescription)
        XCTAssertEqual(option.frame, visible, option.debugDescription)
        XCTAssertEqual(option.value as? String, "オフ")
        selectOption(option)
        XCTAssertEqual(option.value as? String, "オン")
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app, receiving: ["acceleration"])
        app.buttons["capture"].tap()
        expectStatus("記録を保存しました", in: app)
        XCTAssertTrue(option.waitForExistence(timeout: 5))
        XCTAssertFalse(option.isSelected)
        XCTAssertEqual(option.value as? String, "オフ")
        expectSensor("accelerationResult", text: "保存しました", in: app)
        openSensorHistory(in: app)
        checkAndCancelExport(in: app, button: "exportAcceleration",
                             title: "加速度だけのZIPを作成しますか？", contents: "重力を含む3軸の加速度だけ")
        checkAndCancelExport(in: app, button: "export",
                             title: "記録のZIPを作成しますか？", contents: "通常の4種類の動きだけ")
        closeHistory(in: app)
    }

    @MainActor
    private func checkAndCancelExport(in app: XCUIApplication, button: String, title: String, contents: String) {
        let share = app.buttons[button]
        XCTAssertTrue(share.wait(for: \.readyForTap, toEqual: true, timeout: 8), app.debugDescription)
        share.tap()
        let alert = app.alerts[title]
        XCTAssertTrue(alert.waitForExistence(timeout: 6), app.debugDescription)
        let scope = NSPredicate(format: "label CONTAINS %@", contents)
        XCTAssertTrue(alert.staticTexts.matching(scope).firstMatch.waitForExistence(timeout: 6), alert.debugDescription)
        let cancel = alert.buttons["キャンセル"]
        XCTAssertTrue(cancel.wait(for: \.readyForTap, toEqual: true, timeout: 8), alert.debugDescription)
        cancel.tap()
        // Both choices use one alert. Its title can change before the alert finishes closing.
        XCTAssertTrue(alert.waitForNonExistence(timeout: 8), app.debugDescription)
        XCTAssertTrue(app.alerts.firstMatch.waitForNonExistence(timeout: 8), app.debugDescription)
    }

    @MainActor
    func testAltimeterPermissionIsSeparateFromSelectionAndShare() {
        let app = launch(synthetic: true)
        let permission = app.buttons["altimeterAccess"]
        XCTAssertTrue(permission.waitForExistence(timeout: 8))
        permission.tap()
        let option = app.buttons["altimeterOption"]
        selectOption(option)
        XCTAssertTrue(app.staticTexts["altimeterNotice"].exists)
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app, receiving: ["altimeter"])
        app.buttons["capture"].tap()
        expectStatus("記録を保存しました", in: app)
        expectSensor("altimeterResult", text: "保存しました", in: app)
        XCTAssertTrue(option.waitForExistence(timeout: 6))
        XCTAssertFalse(option.isSelected)
        openSensorHistory(in: app)
        let export = app.buttons["exportAltimeter"]
        XCTAssertTrue(export.waitForExistence(timeout: 8), app.debugDescription)
        export.tap()
        XCTAssertTrue(app.alerts["相対高度と気圧だけのZIPを作成しますか？"].waitForExistence(timeout: 6))
        let message = NSPredicate(format: "label CONTAINS %@", "気圧から周囲の環境")
        XCTAssertTrue(app.alerts.staticTexts.matching(message).firstMatch.exists)
        app.alerts.buttons["キャンセル"].tap()
        XCTAssertTrue(app.buttons["export"].isEnabled)
        closeHistory(in: app)
    }

    @MainActor
    func testMultipleSensorsWithLargeText() {
        let app = launch(synthetic: true, large: true)
        let sensors = [("acceleration", "加速度"), ("gyroscope", "角速度"), ("magnetometer", "磁場")]
        for (key, _) in sensors {
            let option = app.buttons[key + "Option"]
            selectOption(option)
        }
        XCTAssertTrue(app.staticTexts["magneticNotice"].exists)
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app, receiving: sensors.map { $0.0 })
        let stop = app.buttons["capture"]
        XCTAssertTrue(stop.wait(for: \.label, toEqual: "記録を終了", timeout: 8), app.debugDescription)
        XCTAssertTrue(stop.isEnabled && stop.isHittable, app.debugDescription)
        stop.tap()
        // Separate a missed stop from the asynchronous wait for the saved session.
        let live = app.descendants(matching: .any).matching(
            NSPredicate(format: "identifier == %@ AND label == %@", "status", "記録中")
        ).firstMatch
        XCTAssertTrue(live.waitForNonExistence(timeout: 8), app.debugDescription)
        expectStatus("記録を保存しました", in: app)
        for (key, _) in sensors {
            expectSensor(key + "Result", text: "保存しました", in: app)
            XCTAssertFalse(app.buttons[key + "Option"].isSelected)
        }
        openSensorHistory(in: app)
        for (key, label) in sensors {
            let export = app.buttons["export" + key.capitalized]
            XCTAssertTrue(export.waitForExistence(timeout: 8), app.debugDescription)
            export.tap()
            let alert = app.alerts[label + "だけのZIPを作成しますか？"]
            XCTAssertTrue(alert.waitForExistence(timeout: 8))
            if key == "magnetometer" {
                let warning = NSPredicate(format: "label CONTAINS %@", "周囲の環境")
                XCTAssertTrue(alert.staticTexts.matching(warning).firstMatch.exists)
            }
            alert.buttons["キャンセル"].tap()
        }
        app.buttons["inspectRecording"].tap()
        let contents = app.staticTexts["removalContents"]
        XCTAssertTrue(contents.waitForExistence(timeout: 8))
        for (_, label) in sensors { XCTAssertTrue(contents.label.contains("追加の" + label)) }
        let image = XCTAttachment(screenshot: app.screenshot())
        image.name = "追加3種類の削除確認"
        image.lifetime = .keepAlways
        add(image)
        app.buttons["cancelRemoval"].tap()
        closeHistory(in: app)
    }

    @MainActor
    func testRemoveOnlyAfterConfirmation() {
        let app = launch(synthetic: true)
        app.buttons["accelerationOption"].tap()
        app.buttons["capture"].tap()
        expectStatus("記録中", in: app, receiving: ["acceleration"])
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
        selectOption(app.buttons["rate-25"])
        let option = app.buttons["displayOption"]
        selectOption(option)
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
