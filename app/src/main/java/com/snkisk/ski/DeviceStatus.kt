package com.snkisk.ski

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.os.StatFs
import java.util.Locale

/** Levels reported by Android, not thermometry or a safety assessment. */
internal enum class ThermalState(val label: String) {
    UNSUPPORTED("非対応"),
    NONE("制限の報告なし"),
    LIGHT("軽度"),
    MODERATE("中程度"),
    SEVERE("強い制限"),
    CRITICAL("非常に強い制限"),
    EMERGENCY("緊急"),
    SHUTDOWN("停止直前");

    companion object {
        fun from(level: Int?) = when (level) {
            PowerManager.THERMAL_STATUS_NONE -> NONE
            PowerManager.THERMAL_STATUS_LIGHT -> LIGHT
            PowerManager.THERMAL_STATUS_MODERATE -> MODERATE
            PowerManager.THERMAL_STATUS_SEVERE -> SEVERE
            PowerManager.THERMAL_STATUS_CRITICAL -> CRITICAL
            PowerManager.THERMAL_STATUS_EMERGENCY -> EMERGENCY
            PowerManager.THERMAL_STATUS_SHUTDOWN -> SHUTDOWN
            else -> null
        }
    }
}

internal data class DeviceStatus(
    val batteryPercent: Int?,
    val powerSave: Boolean?,
    val availableMiB: Long?,
    val thermal: ThermalState?,
    val powerConnected: Boolean?
) {
    val notice: String get() = listOfNotNull(
        "電池残量が少なくなっています".takeIf { batteryPercent != null && batteryPercent <= 15 },
        "空き容量が少なくなっています".takeIf { availableMiB != null && availableMiB < 512 },
        "熱による強い制限が報告されています".takeIf { thermal != null && thermal >= ThermalState.SEVERE }
    ).joinToString("。")

    fun summary(): String {
        val battery = batteryPercent?.let { "$it%" } ?: "不明"
        val space = availableMiB?.let { String.format(Locale.ROOT, "%,d MiB", it) } ?: "不明"
        val saving = when (powerSave) {
            true -> "オン"
            false -> "オフ"
            null -> "不明"
        }
        return "電池 $battery　空き $space\n省電力 $saving　熱状態 ${thermal?.label ?: "不明"}"
    }

    fun csvFields() = listOf(batteryPercent, powerSave, availableMiB, thermal?.name?.lowercase(), powerConnected)
        .joinToString(",") { it?.toString().orEmpty() }

    companion object {
        /** Each optional diagnostic can fail independently of sensor collection. */
        private inline fun <T> query(read: () -> T): T? = try {
            read()
        } catch (_: RuntimeException) {
            null
        }

        fun screenEvent(initial: Boolean, previous: Boolean?, current: Boolean?): String? {
            if (!initial && current == previous) return null
            return when (current) {
                true -> "screen_on"
                false -> "screen_off"
                null -> "screen_unknown"
            }
        }

        fun batteryPercent(level: Int, scale: Int): Int? {
            if (scale <= 0 || level !in 0..scale) return null
            return (level * 100L / scale).toInt()
        }

        private fun batteryLevel(context: Context, status: Intent?): Int {
            val level = status?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
            val scale = status?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
            return batteryPercent(level, scale) ?: context.getSystemService(BatteryManager::class.java)
                .getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        }

        fun availableBytes(context: Context) = StatFs(context.filesDir.path).availableBytes

        fun read(context: Context): DeviceStatus {
            val status = query { context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) }
            return sample(
                Build.VERSION.SDK_INT,
                battery = { batteryLevel(context, status) },
                powerSave = { context.getSystemService(PowerManager::class.java).isPowerSaveMode },
                space = { availableBytes(context) },
                thermal = {
                    if (Build.VERSION.SDK_INT >= 29) context.getSystemService(PowerManager::class.java).currentThermalStatus
                    else null
                },
                plugged = { status?.getIntExtra(BatteryManager.EXTRA_PLUGGED, -1) }
            )
        }

        fun sample(api: Int, battery: () -> Int, powerSave: () -> Boolean, space: () -> Long,
                   thermal: () -> Int?, plugged: () -> Int? = { null }): DeviceStatus {
            val percent = query(battery)?.takeIf { it in 0..100 }
            val available = query(space)?.takeIf { it >= 0 }?.div(1024L * 1024L)
            val level = if (api < 29) ThermalState.UNSUPPORTED else ThermalState.from(query(thermal))
            // A connection does not imply charging. Keep only this flag, never the source type.
            val connected = when (query(plugged)) {
                0 -> false
                BatteryManager.BATTERY_PLUGGED_AC, BatteryManager.BATTERY_PLUGGED_USB,
                BatteryManager.BATTERY_PLUGGED_WIRELESS, BatteryManager.BATTERY_PLUGGED_DOCK -> true
                else -> null
            }
            return DeviceStatus(percent, query(powerSave), available, level, connected)
        }
    }
}
