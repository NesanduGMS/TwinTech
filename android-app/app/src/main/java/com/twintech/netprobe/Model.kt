package com.twintech.netprobe

import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/** Which radio the probes must go through. */
// The three test modes the user can pick on the main screen.
// "key" is the short name saved in the CSV, "label" is the text shown on screen.
enum class ProbeMode(val key: String, val label: String) {
    WIFI("wifi", "Wi-Fi only"),
    CELLULAR("cellular", "Mobile only"),
    AUTO("auto", "Default network");

    companion object {
        // Turns a saved key (e.g. "wifi") back into a mode. Uses Wi-Fi if the key is unknown.
        fun fromKey(k: String?) = entries.firstOrNull { it.key == k } ?: WIFI
    }
}

/** The 8 marked checkpoints of the hostel route (proposal section 3). */
object Checkpoints {
    // Checkpoint 1 is the first name in this list, checkpoint 8 is the last.
    val names = listOf(
        "Our room",
        "Corridor middle",
        "Corridor end",
        "Stairwell",
        "Room other floor",
        "Common room",
        "Hostel entrance",
        "Outside ~30 m",
    )

    // Gets the name of a checkpoint from its number. Returns "none" for 0 (before the first tap).
    fun name(id: Int): String = names.getOrNull(id - 1) ?: "none"
}

/**
 * One CSV row. row_type is "sample" (every interval) or "event"
 * (checkpoint tap, network drop / switch, recovery, run start/stop).
 */
// Every field below becomes one column in the CSV file.
// A "?" type means the value can be empty (for example, no download on this sample).
class SampleRow(
    var epochMs: Long = System.currentTimeMillis(),
    var rowType: String = "sample",
    var event: String? = null,
    var eventDetail: String? = null,
    var seq: Long? = null,
    // run metadata
    var runId: String = "",
    var phone: String = "",
    var model: String = "",
    var android: String = "",
    var operator: String? = null,
    var mode: String = "",
    var period: String = "",
    var repetition: Int = 0,
    var pointId: Int = 0,
    var pointName: String = "",
    // network
    var networkType: String? = null,      // WIFI / CELLULAR / NONE (network the probe used)
    var cellGen: String? = null,          // 4G / 4G+ / 5G NSA / 5G SA ...
    var wifiRssi: Int? = null,
    var wifiLinkMbps: Int? = null,
    var wifiFreqMhz: Int? = null,
    var wifiStd: String? = null,
    var ssidHash: String? = null,
    var cellDbm: Int? = null,
    var cellLevel: Int? = null,
    var lteRsrp: Int? = null,
    var lteRsrq: Int? = null,
    var lteSinr: Int? = null,
    var nrSsRsrp: Int? = null,
    var nrSsSinr: Int? = null,
    // probes
    var latencyMs: Double? = null,
    var latencies: List<Double?> = emptyList(),
    var downloadMbps: Double? = null,
    var downloadBytes: Long? = null,
    var downloadMs: Long? = null,
    var ttfbMs: Long? = null,
    // location
    var lat: Double? = null,
    var lon: Double? = null,
    var accM: Float? = null,
    var locAgeS: Double? = null,
    // misc
    var recoveryMs: Long? = null,
    var sampleMs: Long? = null,
    var error: String? = null,
) {
    /** Signal of the network the probe used; empty when there was none (so a Wi-Fi outage
     *  never puts a cellular dBm into the Wi-Fi signal column). */
    val signalDbm: Int?
        get() = when (networkType) {
            "WIFI" -> wifiRssi
            "CELLULAR" -> cellDbm
            else -> null
        }

    // Turns this row into one line of CSV text.
    fun toCsv(): String {
        // Time in a readable format, e.g. 2026-11-23T20:45:59.664+05:30
        val ts = OffsetDateTime.ofInstant(Instant.ofEpochMilli(epochMs), ZoneId.systemDefault())
            .format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
        // The values must be in the same order as the HEADER list below.
        val values = listOf(
            ts, epochMs, rowType, event, eventDetail, seq,
            runId, phone, model, android, operator, mode, period, repetition, pointId, pointName,
            networkType, cellGen, signalDbm,
            wifiRssi, wifiLinkMbps, wifiFreqMhz, wifiStd, ssidHash,
            cellDbm, cellLevel, lteRsrp, lteRsrq, lteSinr, nrSsRsrp, nrSsSinr,
            latencyMs?.let { fmt(it, 1) },
            latencies.getOrNull(0)?.let { fmt(it, 1) },
            latencies.getOrNull(1)?.let { fmt(it, 1) },
            latencies.getOrNull(2)?.let { fmt(it, 1) },
            downloadMbps?.let { fmt(it, 3) }, downloadBytes, downloadMs, ttfbMs,
            lat?.let { fmt(it, 7) }, lon?.let { fmt(it, 7) }, accM?.let { fmt(it.toDouble(), 1) },
            locAgeS?.let { fmt(it, 1) },
            recoveryMs, sampleMs, error,
        )
        // Empty values become empty cells; values are joined with commas.
        return values.joinToString(",") { esc(it?.toString() ?: "") }
    }

    companion object {
        // The first line of every CSV file: the 46 column names.
        val HEADER = listOf(
            "timestamp", "epoch_ms", "row_type", "event", "event_detail", "seq",
            "run_id", "phone", "model", "android", "operator", "mode", "period", "repetition",
            "point_id", "point_name",
            "network_type", "cell_gen", "signal_dbm",
            "wifi_rssi_dbm", "wifi_link_mbps", "wifi_freq_mhz", "wifi_std", "ssid_hash",
            "cell_dbm", "cell_level", "lte_rsrp", "lte_rsrq", "lte_sinr", "nr_ss_rsrp", "nr_ss_sinr",
            "latency_ms", "latency_1_ms", "latency_2_ms", "latency_3_ms",
            "download_mbps", "download_bytes", "download_ms", "ttfb_ms",
            "lat", "lon", "loc_acc_m", "loc_age_s",
            "recovery_ms", "sample_ms", "error",
        ).joinToString(",")

        // Formats a number with d decimal places, always with a "." (not a ",").
        private fun fmt(v: Double, d: Int) = String.format(Locale.US, "%.${d}f", v)

        // If a value contains a comma, quote or new line, wrap it in quotes so the CSV stays valid.
        private fun esc(s: String): String =
            if (s.any { it == ',' || it == '"' || it == '\n' || it == '\r' })
                "\"" + s.replace("\"", "\"\"") + "\"" else s
    }
}
