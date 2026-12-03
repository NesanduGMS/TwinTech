package com.twintech.netprobe

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.net.wifi.ScanResult
import android.net.wifi.SupplicantState
import android.net.wifi.WifiManager
import android.telephony.CellInfo
import android.telephony.CellSignalStrength
import android.telephony.CellSignalStrengthLte
import android.telephony.CellSignalStrengthNr
import android.telephony.TelephonyCallback
import android.telephony.TelephonyDisplayInfo
import android.telephony.TelephonyManager
import java.security.MessageDigest

// Wi-Fi values read at one moment.
data class WifiReading(
    val rssi: Int,            // signal strength in dBm (closer to 0 = stronger, e.g. -50 good, -80 weak)
    val linkMbps: Int?,       // speed of the radio link between phone and router
    val freqMhz: Int?,        // 2400 = 2.4 GHz band, 5000+ = 5 GHz band
    val standard: String?,    // Wi-Fi version, e.g. 11ac (Wi-Fi 5), 11ax (Wi-Fi 6)
    val ssidHash: String?,    // network name, scrambled for privacy
)

// Cellular (mobile) values read at one moment.
data class CellReading(
    val dbm: Int?,            // main signal strength in dBm
    val level: Int?,          // 0-4 bars, as shown in the status bar
    val generation: String?,  // 4G, 4G+, 5G NSA, 5G SA ...
    val lteRsrp: Int?,        // 4G signal power
    val lteRsrq: Int?,        // 4G signal quality
    val lteSinr: Int?,        // 4G signal vs noise
    val nrSsRsrp: Int?,       // 5G signal power
    val nrSsSinr: Int?,       // 5G signal vs noise
)

/**
 * Signal logger: Wi-Fi RSSI / link speed from WifiManager and cellular dBm / level / 4G-5G
 * from TelephonyManager. 5G NSA is detected through TelephonyDisplayInfo, because in NSA
 * mode getDataNetworkType() still reports LTE.
 */
class SignalReader(private val ctx: Context) {
    // Android's Wi-Fi and phone/telephony services.
    private val wifi = ctx.applicationContext.getSystemService(WifiManager::class.java)
    private val tm = ctx.getSystemService(TelephonyManager::class.java)

    // What the status bar would show (e.g. "5G"). Updated by the callback below.
    @Volatile
    private var displayOverride = TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_NONE
    private var callback: TelephonyCallback? = null

    // Android calls this whenever the network icon (4G / 5G) changes.
    private inner class DisplayCallback : TelephonyCallback(), TelephonyCallback.DisplayInfoListener {
        override fun onDisplayInfoChanged(info: TelephonyDisplayInfo) {
            displayOverride = info.overrideNetworkType
        }
    }

    // Starts listening for 4G/5G icon changes (needs "phone state" permission).
    fun start() {
        if (!has(Manifest.permission.READ_PHONE_STATE)) return
        try {
            val cb = DisplayCallback()
            tm.registerTelephonyCallback(ctx.mainExecutor, cb)
            callback = cb
        } catch (_: SecurityException) {
        }
    }

    // Stops listening at the end of the run.
    fun stop() {
        callback?.let { runCatching { tm.unregisterTelephonyCallback(it) } }
        callback = null
    }

    // Reads the current Wi-Fi signal. Returns null if the phone is not connected to Wi-Fi.
    @Suppress("DEPRECATION")
    fun readWifi(): WifiReading? {
        val info = wifi.connectionInfo ?: return null
        // COMPLETED = fully connected. -127 dBm means "no signal".
        if (info.supplicantState != SupplicantState.COMPLETED || info.rssi <= -127) return null
        // Network name without the quotes Android adds around it.
        val ssid = info.ssid?.removeSurrounding("\"")
            ?.takeUnless { it.isBlank() || it == "<unknown ssid>" }
        return WifiReading(
            rssi = info.rssi,
            linkMbps = info.linkSpeed.takeIf { it > 0 },
            freqMhz = info.frequency.takeIf { it > 0 },
            standard = wifiStandard(info.wifiStandard),
            ssidHash = ssid?.let { hash(it) },
        )
    }

    // Reads the current mobile signal (4G and/or 5G values).
    fun readCell(): CellReading {
        val ss = try { tm.signalStrength } catch (_: SecurityException) { null }
        val list: List<CellSignalStrength> = ss?.cellSignalStrengths.orEmpty()
        // Pick out the 4G (LTE) and 5G (NR) readings, if there are any.
        val lte = list.filterIsInstance<CellSignalStrengthLte>().firstOrNull()
        val nr = list.filterIsInstance<CellSignalStrengthNr>().firstOrNull()
        val gen = generation()

        val lteRsrp = lte?.rsrp?.valid()
        val nrRsrp = nr?.ssRsrp?.valid()
        // Choose one "main" signal value: 5G if we are on 5G, otherwise 4G, otherwise whatever exists.
        val main: Int? = when {
            gen?.startsWith("5G") == true && nrRsrp != null -> nrRsrp
            lteRsrp != null -> lteRsrp
            nrRsrp != null -> nrRsrp
            else -> list.firstOrNull()?.dbm?.valid()
        }
        return CellReading(
            dbm = main,
            level = ss?.level,
            generation = gen,
            lteRsrp = lteRsrp,
            lteRsrq = lte?.rsrq?.valid(),
            lteSinr = lte?.rssnr?.valid(),
            nrSsRsrp = nrRsrp,
            nrSsSinr = nr?.ssSinr?.valid(),
        )
    }

    // Name of the mobile operator (e.g. Dialog, Mobitel).
    fun operatorName(): String? = tm.networkOperatorName?.takeIf { it.isNotBlank() }

    // Works out 2G / 3G / 4G / 4G+ / 5G.
    // Most 5G is "NSA" (5G running on top of 4G). In that case Android still says "LTE",
    // so we also check the status-bar icon (displayOverride) to spot it.
    private fun generation(): String? {
        val type = try {
            tm.dataNetworkType
        } catch (_: SecurityException) {
            return null
        }
        val o = displayOverride
        return when {
            type == TelephonyManager.NETWORK_TYPE_NR -> "5G SA"
            o == TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_NR_NSA ||
                o == TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_NR_ADVANCED -> "5G NSA"
            type == TelephonyManager.NETWORK_TYPE_LTE &&
                o == TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_LTE_CA -> "4G+"
            type == TelephonyManager.NETWORK_TYPE_LTE -> "4G"
            type == TelephonyManager.NETWORK_TYPE_IWLAN -> "IWLAN"
            type in THREE_G -> "3G"
            type == TelephonyManager.NETWORK_TYPE_UNKNOWN -> "none"
            else -> "2G"
        }
    }

    // True if the user gave this permission.
    private fun has(p: String) =
        ctx.checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED

    // Android uses a special number (UNAVAILABLE) for "no value"; turn that into null (empty).
    private fun Int.valid(): Int? = takeIf { it != CellInfo.UNAVAILABLE }

    companion object {
        // All network types that count as 3G.
        private val THREE_G = setOf(
            TelephonyManager.NETWORK_TYPE_UMTS, TelephonyManager.NETWORK_TYPE_HSDPA,
            TelephonyManager.NETWORK_TYPE_HSUPA, TelephonyManager.NETWORK_TYPE_HSPA,
            TelephonyManager.NETWORK_TYPE_HSPAP, TelephonyManager.NETWORK_TYPE_EVDO_0,
            TelephonyManager.NETWORK_TYPE_EVDO_A, TelephonyManager.NETWORK_TYPE_EVDO_B,
            TelephonyManager.NETWORK_TYPE_TD_SCDMA,
        )

        /** SSIDs are never stored in clear text (privacy note in the proposal). */
        // Scrambles the Wi-Fi name with SHA-256 and keeps the first 10 characters.
        // Same name always gives the same code, but the real name cannot be read back.
        fun hash(s: String): String =
            MessageDigest.getInstance("SHA-256").digest(s.toByteArray())
                .joinToString("") { "%02x".format(it) }.take(10)

        // Turns Android's Wi-Fi standard number into a readable name.
        private fun wifiStandard(s: Int): String? = when (s) {
            ScanResult.WIFI_STANDARD_LEGACY -> "11a/b/g"
            ScanResult.WIFI_STANDARD_11N -> "11n"
            ScanResult.WIFI_STANDARD_11AC -> "11ac"
            ScanResult.WIFI_STANDARD_11AX -> "11ax"
            8 -> "11be" // WIFI_STANDARD_11BE (API 33)
            else -> null
        }
    }
}
