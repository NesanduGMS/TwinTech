package com.twintech.netprobe

import android.net.Network
import android.os.SystemClock
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * Network probe using plain HttpURLConnection (no measurement library).
 *  - latency: 3 x HTTP HEAD /ping, reported as the median in ms
 *  - speed:   HTTP GET /file?bytes=N, Mbps = bytes * 8 / total request time
 * If [network] is given, the socket is bound to that network, so a probe in
 * "Wi-Fi only" mode can never silently leave over cellular (and vice versa).
 */
class NetworkProbe(
    baseUrl: String,
    private val phone: String,
    private val runId: String,
) {
    private val base = baseUrl.trim().trimEnd('/')

    data class LatencyResult(val samples: List<Double?>, val medianMs: Double?, val error: String?)

    data class DownloadResult(
        val bytes: Long,
        val totalMs: Long,
        val ttfbMs: Long?,
        val mbps: Double?,
        val error: String?,
    )

    /** One HEAD request; returns round-trip time in ms or throws. */
    fun head(network: Network?, seq: Long, timeoutMs: Int = 3000): Double {
        val conn = open(network, URL("$base/ping?seq=$seq&t=${System.nanoTime()}"))
        conn.requestMethod = "HEAD"
        conn.connectTimeout = timeoutMs
        conn.readTimeout = timeoutMs
        headers(conn, seq)
        val t0 = SystemClock.elapsedRealtimeNanos()
        val code = conn.responseCode
        val ms = (SystemClock.elapsedRealtimeNanos() - t0) / 1e6
        // No disconnect(): lets the connection be kept alive and reused by the next HEAD.
        runCatching { conn.inputStream.close() }
        if (code !in 200..299) throw IOException("HTTP $code")
        return ms
    }

    fun latency(network: Network?, seq: Long, count: Int = 3): LatencyResult {
        val out = ArrayList<Double?>(count)
        var err: String? = null
        repeat(count) {
            try {
                out += head(network, seq)
            } catch (e: Exception) {
                out += null
                err = shortError(e)
            }
        }
        val ok = out.filterNotNull().sorted()
        val median = when {
            ok.isEmpty() -> null
            ok.size % 2 == 1 -> ok[ok.size / 2]
            else -> (ok[ok.size / 2 - 1] + ok[ok.size / 2]) / 2
        }
        return LatencyResult(out, median, if (ok.isEmpty()) err else null)
    }

    fun download(network: Network?, bytes: Int, seq: Long, deadlineMs: Long = 20_000): DownloadResult {
        val t0 = SystemClock.elapsedRealtimeNanos()
        fun elapsedMs() = (SystemClock.elapsedRealtimeNanos() - t0) / 1_000_000
        var read = 0L
        var ttfb: Long? = null
        var conn: HttpURLConnection? = null
        try {
            conn = open(network, URL("$base/file?bytes=$bytes&seq=$seq&t=${System.nanoTime()}"))
            conn.connectTimeout = 5000
            conn.readTimeout = 8000
            headers(conn, seq)
            val code = conn.responseCode
            ttfb = elapsedMs()
            if (code !in 200..299) throw IOException("HTTP $code")
            conn.inputStream.use { input ->
                val buf = ByteArray(64 * 1024)
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break
                    read += n
                    if (elapsedMs() > deadlineMs) {
                        val ms = elapsedMs()
                        return DownloadResult(read, ms, ttfb, mbps(read, ms), "deadline_partial")
                    }
                }
            }
            val ms = elapsedMs()
            val err = if (read < bytes) "short_read" else null
            return DownloadResult(read, ms, ttfb, mbps(read, ms), err)
        } catch (e: Exception) {
            return DownloadResult(read, elapsedMs(), ttfb, null, shortError(e))
        } finally {
            conn?.disconnect()
        }
    }

    private fun open(network: Network?, url: URL): HttpURLConnection =
        (network?.openConnection(url) ?: url.openConnection()) as HttpURLConnection

    private fun headers(conn: HttpURLConnection, seq: Long) {
        conn.useCaches = false
        conn.setRequestProperty("Cache-Control", "no-cache")
        conn.setRequestProperty("Accept-Encoding", "identity")
        conn.setRequestProperty("X-Phone", phone)
        conn.setRequestProperty("X-Run", runId)
        conn.setRequestProperty("X-Seq", seq.toString())
    }

    private fun mbps(bytes: Long, ms: Long): Double? =
        if (ms <= 0 || bytes <= 0) null else bytes * 8.0 / (ms / 1000.0) / 1e6

    companion object {
        fun shortError(e: Throwable): String =
            (e.javaClass.simpleName + (e.message?.let { ": $it" } ?: "")).take(120)
    }
}
