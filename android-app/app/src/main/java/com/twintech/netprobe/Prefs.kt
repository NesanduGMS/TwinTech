package com.twintech.netprobe

import android.content.Context
import android.os.Build

/** Run settings, entered on the main screen and read by the service at start. */
data class RunConfig(
    val serverUrl: String,
    val phoneLabel: String,
    val mode: ProbeMode,
    val period: String,          // "peak", "offpeak" or "test"
    val repetition: Int,
    val intervalSec: Int,
    val downloadEvery: Int,      // run the 1 MB download every N samples (1 = every sample)
    val downloadKb: Int,
)

// Saves and loads the run settings on the phone, so they are still there next time the app opens.
object Prefs {
    private const val FILE = "netprobe"

    // Reads the saved settings. If something was never saved, the default value is used.
    fun load(ctx: Context): RunConfig {
        val p = ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE)
        return RunConfig(
            serverUrl = p.getString("serverUrl", "http://192.168.1.10:8080") ?: "",
            phoneLabel = p.getString("phoneLabel", defaultPhoneLabel()) ?: defaultPhoneLabel(),
            mode = ProbeMode.fromKey(p.getString("mode", ProbeMode.WIFI.key)),
            period = p.getString("period", "test") ?: "test",
            repetition = p.getInt("repetition", 1),
            intervalSec = p.getInt("intervalSec", 5),
            downloadEvery = p.getInt("downloadEvery", 1),
            downloadKb = p.getInt("downloadKb", 1024),
        )
    }

    // Writes all settings to the phone's storage.
    fun save(ctx: Context, c: RunConfig) {
        ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit()
            .putString("serverUrl", c.serverUrl)
            .putString("phoneLabel", c.phoneLabel)
            .putString("mode", c.mode.key)
            .putString("period", c.period)
            .putInt("repetition", c.repetition)
            .putInt("intervalSec", c.intervalSec)
            .putInt("downloadEvery", c.downloadEvery)
            .putInt("downloadKb", c.downloadKb)
            .apply()
    }

    /** Short tag for the three study phones; falls back to the model name. */
    // Looks at the phone's model number to fill in S25U / A36 / A15 automatically.
    fun defaultPhoneLabel(): String {
        val m = Build.MODEL.uppercase()
        return when {
            m.startsWith("SM-S938") -> "S25U"
            m.startsWith("SM-A366") -> "A36"
            m.startsWith("SM-A155") || m.startsWith("SM-A156") -> "A15"
            // Any other phone: use its model name, keeping only letters, numbers and "-".
            else -> Build.MODEL.replace(Regex("[^A-Za-z0-9-]"), "")
        }
    }
}
