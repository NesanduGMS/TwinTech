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
    // Server address without spaces or a "/" at the end, e.g. https://xyz.trycloudflare.com
    private val base = baseUrl.trim().trimEnd('/')

    // Result of the latency test: the 3 times (null = that try failed), their median, and any error.
    data class LatencyResult(val samples: List<Double?>, val medianMs: Double?, val error: String?)

    // Result of the download test.
    data class DownloadResult(
        val bytes: Long,      // how many bytes arrived
        val totalMs: Long,    // how long the whole download took
        val ttfbMs: Long?,    // time until the server started answering ("time to first byte")
        val mbps: Double?,    // download speed in megabits per second
        val error: String?,
    )

    /** One HEAD request; returns round-trip time in ms or throws. */
    // A HEAD request asks the server for an empty answer, so the time measured is just the
    // round trip phone -> server -> phone (the latency).
    fun head(network: Network?, seq: Long, timeoutMs: Int = 3000): Double {
        // The "t=" part makes every URL different so no cache can answer instead of the server.
        val conn = open(network, URL("$base/ping?seq=$seq&t=${System.nanoTime()}"))
        conn.requestMethod = "HEAD"
        conn.connectTimeout = timeoutMs
        conn.readTimeout = timeoutMs
        headers(conn, seq)
        // Start the stopwatch, send the request, wait for the answer, stop the stopwatch.
        val t0 = SystemClock.elapsedRealtimeNanos()
        val code = conn.responseCode
        val ms = (SystemClock.elapsedRealtimeNanos() - t0) / 1e6
        // No disconnect(): lets the connection be kept alive and reused by the next HEAD.
        runCatching { conn.inputStream.close() }
        // Anything other than a 2xx "OK" answer counts as a failure.
        if (code !in 200..299) throw IOException("HTTP $code")
        return ms
    }

    // Latency test: send 3 HEAD requests and keep the middle value (the median).
    // The median ignores one unusually slow try, e.g. the first one that also opens the connection.
    fun latency(network: Network?, seq: Long, count: Int = 3): LatencyResult {
        val out = ArrayList<Double?>(count)
        var err: String? = null
        repeat(count) {
            try {
                out += head(network, seq)
            } catch (e: Exception) {
                // This try failed: store "null" and remember why.
                out += null
                err = shortError(e)
            }
        }
        // Sort the successful times and pick the middle one.
        val ok = out.filterNotNull().sorted()
        val median = when {
            ok.isEmpty() -> null
            ok.size % 2 == 1 -> ok[ok.size / 2]
            else -> (ok[ok.size / 2 - 1] + ok[ok.size / 2]) / 2
        }
        // Only report an error if all tries failed.
        return LatencyResult(out, median, if (ok.isEmpty()) err else null)
    }

    // Speed test: download a file of the given size and work out the speed.
    // Gives up after 20 seconds (deadlineMs) and keeps whatever arrived.
    fun download(network: Network?, bytes: Int, seq: Long, deadlineMs: Long = 20_000): DownloadResult {
        val t0 = SystemClock.elapsedRealtimeNanos()
        // Small helper: milliseconds since the download started.
        fun elapsedMs() = (SystemClock.elapsedRealtimeNanos() - t0) / 1_000_000
        var read = 0L
        var ttfb: Long? = null
        var conn: HttpURLConnection? = null
        try {
            conn = open(network, URL("$base/file?bytes=$bytes&seq=$seq&t=${System.nanoTime()}"))
            conn.connectTimeout = 5000
            conn.readTimeout = 8000
            headers(conn, seq)
            // Wait for the server's answer; that moment is the "time to first byte".
            val code = conn.responseCode
            ttfb = elapsedMs()
            if (code !in 200..299) throw IOException("HTTP $code")
            // Read the file in 64 KB pieces and count the bytes (the data itself is thrown away).
            conn.inputStream.use { input ->
                val buf = ByteArray(64 * 1024)
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break          // -1 means the file has ended
                    read += n
                    // Too slow: stop here and report the part that arrived.
                    if (elapsedMs() > deadlineMs) {
                        val ms = elapsedMs()
                        return DownloadResult(read, ms, ttfb, mbps(read, ms), "deadline_partial")
                    }
                }
            }
            val ms = elapsedMs()
            // If fewer bytes arrived than asked for, mark it as a "short_read".
            val err = if (read < bytes) "short_read" else null
            return DownloadResult(read, ms, ttfb, mbps(read, ms), err)
        } catch (e: Exception) {
            // Connection failed or broke: no speed, but keep the error message.
            return DownloadResult(read, elapsedMs(), ttfb, null, shortError(e))
        } finally {
            // Always close the connection at the end.
            conn?.disconnect()
        }
    }

    // Opens a connection. If a network is given (Wi-Fi or mobile), the connection is forced
    // through that network only. Otherwise the phone's normal default network is used.
    private fun open(network: Network?, url: URL): HttpURLConnection =
        (network?.openConnection(url) ?: url.openConnection()) as HttpURLConnection

    // Extra information sent with every request.
    private fun headers(conn: HttpURLConnection, seq: Long) {
        // Never use a cached (saved) answer; always go to the server.
        conn.useCaches = false
        conn.setRequestProperty("Cache-Control", "no-cache")
        // Ask for no compression, so 1 MB really means 1 MB travels over the network.
        conn.setRequestProperty("Accept-Encoding", "identity")
        // Labels so the server log can be matched with the phone's CSV later.
        conn.setRequestProperty("X-Phone", phone)
        conn.setRequestProperty("X-Run", runId)
        conn.setRequestProperty("X-Seq", seq.toString())
    }

    // Speed formula: bits / seconds / 1,000,000 = Mbps.
    private fun mbps(bytes: Long, ms: Long): Double? =
        if (ms <= 0 || bytes <= 0) null else bytes * 8.0 / (ms / 1000.0) / 1e6

    companion object {
        // Turns an error into a short text (max 120 characters) for the CSV "error" column.
        fun shortError(e: Throwable): String =
            (e.javaClass.simpleName + (e.message?.let { ": $it" } ?: "")).take(120)
    }
}
