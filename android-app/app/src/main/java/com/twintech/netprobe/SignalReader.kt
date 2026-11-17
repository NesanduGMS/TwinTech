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

data class WifiReading(
    val rssi: Int,
    val linkMbps: Int?,
    val freqMhz: Int?,
    val standard: String?,
    val ssidHash: String?,
)

data class CellReading(
    val dbm: Int?,
    val level: Int?,
    val generation: String?,
    val lteRsrp: Int?,
    val lteRsrq: Int?,
    val lteSinr: Int?,
    val nrSsRsrp: Int?,
    val nrSsSinr: Int?,
)

/**
 * Signal logger: Wi-Fi RSSI / link speed from WifiManager and cellular dBm / level / 4G-5G
 * from TelephonyManager. 5G NSA is detected through TelephonyDisplayInfo, because in NSA
 * mode getDataNetworkType() still reports LTE.
 */
class SignalReader(private val ctx: Context) {
    private val wifi = ctx.applicationContext.getSystemService(WifiManager::class.java)
    private val tm = ctx.getSystemService(TelephonyManager::class.java)

    @Volatile
    private var displayOverride = TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_NONE
    private var callback: TelephonyCallback? = null

    private inner class DisplayCallback : TelephonyCallback(), TelephonyCallback.DisplayInfoListener {
        override fun onDisplayInfoChanged(info: TelephonyDisplayInfo) {
            displayOverride = info.overrideNetworkType
        }
    }

    fun start() {
        if (!has(Manifest.permission.READ_PHONE_STATE)) return
        try {
            val cb = DisplayCallback()
            tm.registerTelephonyCallback(ctx.mainExecutor, cb)
            callback = cb
        } catch (_: SecurityException) {
        }
    }

    fun stop() {
        callback?.let { runCatching { tm.unregisterTelephonyCallback(it) } }
        callback = null
    }

    @Suppress("DEPRECATION")
    fun readWifi(): WifiReading? {
        val info = wifi.connectionInfo ?: return null
        if (info.supplicantState != SupplicantState.COMPLETED || info.rssi <= -127) return null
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

    fun readCell(): CellReading {
        val ss = try { tm.signalStrength } catch (_: SecurityException) { null }
        val list: List<CellSignalStrength> = ss?.cellSignalStrengths.orEmpty()
        val lte = list.filterIsInstance<CellSignalStrengthLte>().firstOrNull()
        val nr = list.filterIsInstance<CellSignalStrengthNr>().firstOrNull()
        val gen = generation()

        val lteRsrp = lte?.rsrp?.valid()
        val nrRsrp = nr?.ssRsrp?.valid()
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

    fun operatorName(): String? = tm.networkOperatorName?.takeIf { it.isNotBlank() }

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

    private fun has(p: String) =
        ctx.checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED

    private fun Int.valid(): Int? = takeIf { it != CellInfo.UNAVAILABLE }

    companion object {
        private val THREE_G = setOf(
            TelephonyManager.NETWORK_TYPE_UMTS, TelephonyManager.NETWORK_TYPE_HSDPA,
            TelephonyManager.NETWORK_TYPE_HSUPA, TelephonyManager.NETWORK_TYPE_HSPA,
            TelephonyManager.NETWORK_TYPE_HSPAP, TelephonyManager.NETWORK_TYPE_EVDO_0,
            TelephonyManager.NETWORK_TYPE_EVDO_A, TelephonyManager.NETWORK_TYPE_EVDO_B,
            TelephonyManager.NETWORK_TYPE_TD_SCDMA,
        )

        /** SSIDs are never stored in clear text (privacy note in the proposal). */
        fun hash(s: String): String =
            MessageDigest.getInstance("SHA-256").digest(s.toByteArray())
                .joinToString("") { "%02x".format(it) }.take(10)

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
