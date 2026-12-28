import Foundation

enum TravelAccess { case undecided, authorized, reducedAccuracy, denied, restricted, unavailable }

@MainActor
protocol TravelPermissionSource: AnyObject {
    var travelAccess: TravelAccess { get }
    func requestTravelAccess(_ reply: @escaping @MainActor () -> Void)
    func cancelTravelAccess()
    func makeTravelSource() -> any TravelSource
}

#if os(iOS)
import CoreLocation
import UIKit

private func permission(_ manager: CLLocationManager) -> TravelAccess {
    switch manager.authorizationStatus {
    case .notDetermined: .undecided
    case .authorizedAlways, .authorizedWhenInUse:
        manager.accuracyAuthorization == .fullAccuracy ? .authorized : .reducedAccuracy
    case .denied: .denied
    case .restricted: .restricted
    @unknown default: .unavailable
    }
}

/// This manager handles the permission prompt only. It never asks for a fix.
@MainActor
final class TravelPermission: NSObject, TravelPermissionSource, @preconcurrency CLLocationManagerDelegate {
    private let manager = CLLocationManager()
    private var reply: (@MainActor () -> Void)?
    var travelAccess: TravelAccess { permission(manager) }

    func requestTravelAccess(_ reply: @escaping @MainActor () -> Void) {
        guard travelAccess == .undecided, UIApplication.shared.applicationState == .active else {
            reply()
            return
        }
        self.reply = reply
        manager.delegate = self
        manager.requestWhenInUseAuthorization()
    }

    func cancelTravelAccess() {
        manager.delegate = nil
        reply = nil
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        guard manager === self.manager, travelAccess != .undecided else { return }
        let callback = reply
        cancelTravelAccess()
        callback?()
    }

    func makeTravelSource() -> any TravelSource { LocationInput() }
}

/// One manager per recording on the main run loop. Stop can arrive before
/// the queued start runs, even when the caller is already back in the app.
@MainActor
private final class LocationInput: NSObject, TravelSource, @preconcurrency CLLocationManagerDelegate {
    private final class Lifetime: @unchecked Sendable {
        private let lock = NSLock()
        private var ended = false
        var active: Bool { lock.withLock { !ended } }
        func finish() { lock.withLock { ended = true } }
    }
    nonisolated private let lifetime = Lifetime()
    private var manager: CLLocationManager?
    private var receive: (@Sendable (TravelEvent) -> Void)?

    nonisolated func startTravel(_ receive: @escaping @Sendable (TravelEvent) -> Void) {
        DispatchQueue.main.async { [self] in
            guard lifetime.active, manager == nil else { return }
            self.receive = receive
            let driver = CLLocationManager()
            manager = driver
            guard canRecord(driver) else { return }
            driver.desiredAccuracy = kCLLocationAccuracyBest
            driver.distanceFilter = kCLDistanceFilterNone
            driver.activityType = .fitness
            driver.pausesLocationUpdatesAutomatically = false
            driver.delegate = self
            if lifetime.active { driver.startUpdatingLocation() }
        }
    }

    nonisolated func stopTravel() {
        lifetime.finish()
        DispatchQueue.main.async { [self] in close() }
    }

    private func close() {
        lifetime.finish()
        manager?.delegate = nil
        manager?.stopUpdatingLocation()
        manager = nil
        receive = nil
    }

    private func fail(_ event: TravelEvent) {
        let callback = receive
        close()
        callback?(event)
    }

    private func canRecord(_ driver: CLLocationManager) -> Bool {
        guard driver === manager, lifetime.active else { return false }
        guard UIApplication.shared.applicationState == .active else {
            fail(.unavailable)
            return false
        }
        switch permission(driver) {
        case .authorized: return true
        case .reducedAccuracy: fail(.reducedAccuracy)
        case .undecided, .denied, .restricted: fail(.denied)
        case .unavailable: fail(.unavailable)
        }
        return false
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        _ = canRecord(manager)
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard canRecord(manager) else { return }
        let stamp = MotionTime.now()
        for location in locations {
            guard lifetime.active else { return }
            let info = location.sourceInformation
            receive?(.fix(TravelFix(measured: location.timestamp, receipt: stamp,
                                    speed: location.speed, speedAccuracy: location.speedAccuracy,
                                    course: location.course, courseAccuracy: location.courseAccuracy,
                                    horizontalAccuracy: location.horizontalAccuracy,
                                    simulated: info?.isSimulatedBySoftware, accessory: info?.isProducedByAccessory)))
        }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        guard manager === self.manager, lifetime.active else { return }
        switch (error as? CLError)?.code {
        case .locationUnknown: return
        case .denied: fail(.denied)
        default: fail(.failure)
        }
    }
}
#endif
