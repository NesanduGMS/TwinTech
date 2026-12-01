package com.twintech.netprobe

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleService
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Run controller: foreground service that takes one sample every [RunConfig.intervalSec]
 * seconds, logs checkpoint taps and network events, and measures recovery time after a
 * drop or switch.
 */
class MeasurementService : LifecycleService() {

    companion object {
        const val ACTION_START = "com.twintech.netprobe.START"
        const val ACTION_STOP = "com.twintech.netprobe.STOP"
        const val ACTION_CHECKPOINT = "com.twintech.netprobe.CHECKPOINT"
        const val ACTION_MARK = "com.twintech.netprobe.MARK"
        const val EXTRA_POINT = "point"
        const val EXTRA_NOTE = "note"
        private const val CHANNEL = "run"
        private const val NOTIF_ID = 1
        private const val RECOVERY_LIMIT_MS = 180_000L

        fun send(ctx: Context, action: String, extras: Intent.() -> Unit = {}) {
            val i = Intent(ctx, MeasurementService::class.java).setAction(action).apply(extras)
            if (action == ACTION_START) ContextCompat.startForegroundService(ctx, i)
            else ctx.startService(i)
        }

        fun logDir(ctx: Context): File = File(ctx.getExternalFilesDir(null), "logs")
    }

    private lateinit var config: RunConfig
    private lateinit var runId: String
    private lateinit var logger: CsvLogger
    private lateinit var signal: SignalReader
    private lateinit var location: LocationTagger
    private lateinit var watcher: NetworkWatcher
    private lateinit var probe: NetworkProbe
    private var operator: String? = null

    private var running = false
    private var loopJob: Job? = null
    private var recoveryJob: Job? = null
    private var wakeLock: PowerManager.WakeLock? = null

    @Volatile private var pointId = 0
    @Volatile private var recoveryStartMs = 0L
    @Volatile private var recoveryCause = ""

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        when (intent?.action) {
            ACTION_START -> startRun()
            ACTION_STOP -> stopRun()
            ACTION_CHECKPOINT -> if (running) checkpoint(intent.getIntExtra(EXTRA_POINT, 0))
            ACTION_MARK -> if (running) logEvent("manual_mark", intent.getStringExtra(EXTRA_NOTE) ?: "")
            else -> if (!running) stopSelf()
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        if (running) stopRun()
        super.onDestroy()
    }

    // ---------------------------------------------------------------- run lifecycle

    private fun startRun() {
        if (running) return
        startForeground(
            NOTIF_ID, notification("Starting…"),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION,
        )
        config = Prefs.load(this)
        val stamp = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date())
        runId = "${config.phoneLabel}_${stamp}"
        val name = "${config.phoneLabel}_${config.mode.key}_${config.period}_r${config.repetition}_$stamp.csv"
        logger = CsvLogger(File(logDir(this), name))

        signal = SignalReader(this).also { it.start() }
        location = LocationTagger(this).also { it.start() }
        operator = signal.operatorName()
        probe = NetworkProbe(config.serverUrl, config.phoneLabel, runId)
        watcher = NetworkWatcher(this, config.mode, ::onNetworkEvent).also { it.start() }

        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "NetProbe:run")
            .apply { acquire(3 * 60 * 60 * 1000L) }

        running = true
        pointId = 0
        RunState.update {
            LiveStatus(
                running = true, startedAtMs = System.currentTimeMillis(), fileName = name,
                mode = config.mode,
            )
        }
        logEvent("run_start", "server=${config.serverUrl} interval=${config.intervalSec}s " +
            "dl=${config.downloadKb}KB every ${config.downloadEvery}")
        loopJob = lifecycleScope.launch(Dispatchers.IO) { sampleLoop() }
    }

    private fun stopRun() {
        if (!running) {
            stopSelf()
            return
        }
        running = false
        loopJob?.cancel()
        recoveryJob?.cancel()
        logEvent("run_stop", "rows=${logger.rows + 1}")
        watcher.stop()
        location.stop()
        signal.stop()
        logger.close()
        wakeLock?.let { if (it.isHeld) it.release() }
        RunState.update { it.copy(running = false) }
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    // ---------------------------------------------------------------- sampling

    private suspend fun kotlinx.coroutines.CoroutineScope.sampleLoop() {
        val intervalMs = config.intervalSec * 1000L
        var next = SystemClock.elapsedRealtime()
        var seq = 0L
        while (isActive) {
            seq++
            takeSample(seq)
            next += intervalMs
            val wait = next - SystemClock.elapsedRealtime()
            if (wait > 0) delay(wait) else next = SystemClock.elapsedRealtime() // overran: no burst
        }
    }

    private fun takeSample(seq: Long) {
        val t0 = SystemClock.elapsedRealtime()
        val row = snapshot("sample")
        row.seq = seq
        when (val target = watcher.resolve()) {
            is NetworkWatcher.Target.Unavailable -> {
                row.networkType = "NONE"
                row.error = "no_${config.mode.key}_network"
            }
            is NetworkWatcher.Target.Ready -> {
                row.networkType = target.transport
                val lat = probe.latency(target.network, seq)
                row.latencies = lat.samples
                row.latencyMs = lat.medianMs
                var err = lat.error
                if (config.downloadEvery <= 1 || (seq - 1) % config.downloadEvery == 0L) {
                    val dl = probe.download(target.network, config.downloadKb * 1024, seq)
                    row.downloadMbps = dl.mbps
                    row.downloadBytes = dl.bytes
                    row.downloadMs = dl.totalMs
                    row.ttfbMs = dl.ttfbMs
                    if (dl.error != null) err = listOfNotNull(err, "dl:${dl.error}").joinToString("; ")
                }
                row.error = err
            }
        }
        row.sampleMs = SystemClock.elapsedRealtime() - t0
        if (!running) return
        logger.write(row)
        RunState.update {
            it.copy(
                samples = it.samples + 1,
                last = row,
                lastError = row.error ?: it.lastError,
                failedSamples = it.failedSamples + if (row.error != null) 1 else 0,
            )
        }
        updateNotification(row)
    }

    /** Fills metadata, signal and location (no probes). */
    private fun snapshot(type: String): SampleRow {
        val row = SampleRow(rowType = type)
        row.runId = runId
        row.phone = config.phoneLabel
        row.model = Build.MODEL
        row.android = Build.VERSION.RELEASE
        row.operator = operator
        row.mode = config.mode.key
        row.period = config.period
        row.repetition = config.repetition
        row.pointId = pointId
        row.pointName = Checkpoints.name(pointId)

        signal.readWifi()?.let {
            row.wifiRssi = it.rssi
            row.wifiLinkMbps = it.linkMbps
            row.wifiFreqMhz = it.freqMhz
            row.wifiStd = it.standard
            row.ssidHash = it.ssidHash
        }
        signal.readCell().let {
            row.cellDbm = it.dbm
            row.cellLevel = it.level
            row.cellGen = it.generation
            row.lteRsrp = it.lteRsrp
            row.lteRsrq = it.lteRsrq
            row.lteSinr = it.lteSinr
            row.nrSsRsrp = it.nrSsRsrp
            row.nrSsSinr = it.nrSsSinr
        }
        location.last?.let {
            row.lat = it.latitude
            row.lon = it.longitude
            row.accM = it.accuracy
            row.locAgeS = location.ageSeconds(it)
        }
        return row
    }

    // ---------------------------------------------------------------- events

    private fun checkpoint(id: Int) {
        pointId = id
        RunState.update { it.copy(pointId = id) }
        logEvent("checkpoint", "$id ${Checkpoints.name(id)}")
    }

    private fun logEvent(event: String, detail: String, recoveryMs: Long? = null) {
        if (!::logger.isInitialized) return
        val row = snapshot("event")
        row.event = event
        row.eventDetail = detail
        row.recoveryMs = recoveryMs
        if (::watcher.isInitialized) {
            row.networkType = (watcher.resolve() as? NetworkWatcher.Target.Ready)?.transport ?: "NONE"
        }
        logger.write(row)
        val label = "$event $detail".trim() + (recoveryMs?.let { " (${it} ms)" } ?: "")
        RunState.update { it.copy(lastEvent = label) }
    }

    private fun onNetworkEvent(event: String, detail: String) {
        if (!running) return
        logEvent(event, detail)
        if (event == "default_lost" || event == "default_switch" || event == "target_lost") {
            startRecovery("$event $detail")
        }
    }

    /**
     * Recovery time: from the first drop/switch until a HEAD request on the probe network
     * succeeds again. Polled every 250 ms, independent of the 5 s sample clock.
     * A second event while recovering does not reset the clock.
     */
    private fun startRecovery(cause: String) {
        if (recoveryJob?.isActive == true) return
        recoveryStartMs = SystemClock.elapsedRealtime()
        recoveryCause = cause
        recoveryJob = lifecycleScope.launch(Dispatchers.IO) {
            var attempt = 0L
            while (isActive) {
                val elapsed = SystemClock.elapsedRealtime() - recoveryStartMs
                if (elapsed > RECOVERY_LIMIT_MS) {
                    logEvent("recovery_timeout", recoveryCause, elapsed)
                    return@launch
                }
                val target = watcher.resolve()
                if (target is NetworkWatcher.Target.Ready) {
                    try {
                        probe.head(target.network, -(++attempt), timeoutMs = 1500)
                        logEvent(
                            "recovered", recoveryCause,
                            SystemClock.elapsedRealtime() - recoveryStartMs,
                        )
                        return@launch
                    } catch (_: Exception) {
                    }
                }
                delay(250)
            }
        }
    }

    // ---------------------------------------------------------------- notification

    private fun notification(text: String): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, getString(R.string.channel_name), NotificationManager.IMPORTANCE_LOW)
            )
        }
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_probe)
            .setContentTitle("NetProbe measuring")
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(open)
            .build()
    }

    private fun updateNotification(r: SampleRow) {
        val text = "P${r.pointId} · ${r.networkType} · ${r.signalDbm ?: "-"} dBm · " +
            "${r.latencyMs?.let { "%.0f".format(it) } ?: "-"} ms · " +
            "${r.downloadMbps?.let { "%.1f".format(it) } ?: "-"} Mbps"
        getSystemService(NotificationManager::class.java).notify(NOTIF_ID, notification(text))
    }
}
