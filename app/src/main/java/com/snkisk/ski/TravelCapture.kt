package com.snkisk.ski

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Bundle
import android.os.Handler
import android.os.SystemClock.elapsedRealtimeNanos
import java.io.File
import java.io.IOException

/** A single private log. Only an explicit resume can replace a paused subscription. */
internal class TravelCapture(
    private val context: Context,
    private val input: Handler,
    private val writer: Handler,
    private val window: RecordingWindow
) {
    private val manager by lazy { context.getSystemService(LocationManager::class.java) }
    @Volatile private var cancelled = false
    val active get() = listener != null && !closed && !cancelled && log?.active == true
    val resumable get() = !closed && !cancelled && log?.state == TravelState.PAUSED

    fun cancel() { cancelled = true }
    private var log: TravelLog? = null
    @Volatile private var listener: LocationListener? = null
    private var closed = false
    private var failed = false
    private var lastCheckNs = 0L

    val message get() = if (failed) TravelState.FAILED.message else log?.message ?: TravelState.WAITING.message

    private fun subscription() = object : LocationListener {
        override fun onLocationChanged(location: Location) {
            val now = elapsedRealtimeNanos()
            if (cancelled || listener !== this || window.expired(now)) return
            val sample = TravelSample(location.elapsedRealtimeNanos, now,
                if (location.hasSpeed()) location.speed else null,
                if (location.hasSpeedAccuracy()) location.speedAccuracyMetersPerSecond else null,
                if (location.hasBearing()) location.bearing else null,
                if (location.hasBearingAccuracy()) location.bearingAccuracyDegrees else null)
            writer.post {
                if (active && listener === this) {
                    val reason = unavailable(context, checkProvider = false)
                    if (reason != null) stop(reason, now)
                    else write { it.record(sample) }
                }
            }
        }

        override fun onProviderDisabled(provider: String) {
            val now = elapsedRealtimeNanos()
            writer.post { if (active && listener === this) stop(TravelState.DISABLED, now) }
        }

        override fun onProviderEnabled(provider: String) = Unit

        @Deprecated("Required for Android 8")
        override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) = Unit
    }

    fun start(directory: File, blocked: TravelState?) {
        if (closed || cancelled) return
        try {
            log = TravelLog(directory, window.startNs)
            subscribe(blocked)
        } catch (_: IOException) {
            abort()
        } catch (_: RuntimeException) {
            abort()
        }
    }

    fun pause(now: Long) {
        if (!active) return
        unregister()
        if (listener != null) throw IOException("Unable to suspend GPS")
        write { it.update(TravelState.PAUSED, now) }
    }

    fun resume(now: Long) {
        if (!resumable || window.expired(now)) return
        write { it.update(TravelState.WAITING, now) }
        if (!closed && !cancelled) subscribe(null)
    }

    private fun subscribe(blocked: TravelState?) {
        try {
            val reason = blocked ?: unavailable(context)
            if (reason != null) {
                stop(reason)
                return
            }
            if (context.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
                stop(TravelState.DENIED)
                return
            }
            if (cancelled) {
                stop()
                return
            }
            val current = subscription()
            listener = current
            manager.requestLocationUpdates(LocationManager.GPS_PROVIDER, TravelLog.INTERVAL_MS, 0f,
                current, input.looper)
        } catch (_: SecurityException) {
            if (log == null) abort() else stop(TravelState.DENIED)
        } catch (_: RuntimeException) {
            if (log == null) abort() else stop(TravelState.FAILED)
        }
    }

    fun tick(now: Long) {
        if (!active) {
            unregister()
            return
        }
        if (now - lastCheckNs >= 1_000_000_000L) {
            lastCheckNs = now
            val reason = unavailable(context, checkProvider = false)
            if (reason != null) {
                stop(reason, now)
                return
            }
        }
        write { it.tick(now) }
    }

    fun stop(reason: TravelState = TravelState.STOPPED, now: Long = elapsedRealtimeNanos()) {
        cancel()
        unregister()
        if (closed) return
        closed = true
        write { it.update(reason, now) }
    }

    private fun unregister() {
        val current = listener ?: return
        try {
            manager.removeUpdates(current)
            listener = null
        } catch (_: RuntimeException) {
            failed = true
        }
    }

    private fun abort() {
        failed = true
        cancel()
        closed = true
        unregister()
    }

    private inline fun write(block: (TravelLog) -> Unit) {
        try {
            log?.let(block)
        } catch (_: IOException) {
            abort()
        } catch (_: RuntimeException) {
            abort()
        }
    }

    companion object {
        /** A denied or unavailable position source must not reject motion capture. */
        fun unavailable(context: Context, checkProvider: Boolean = true): TravelState? = try {
            val manager = context.getSystemService(LocationManager::class.java)
            when {
                context.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED ->
                    if (context.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED)
                        TravelState.APPROXIMATE else TravelState.DENIED
                manager == null || (checkProvider && !manager.allProviders.contains(LocationManager.GPS_PROVIDER)) ->
                    TravelState.UNAVAILABLE
                !manager.isProviderEnabled(LocationManager.GPS_PROVIDER) -> TravelState.DISABLED
                else -> null
            }
        } catch (_: RuntimeException) {
            TravelState.FAILED
        }
    }
}
