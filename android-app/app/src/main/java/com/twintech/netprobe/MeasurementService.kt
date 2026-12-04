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
// This is the "brain" of the app. It runs in the background (even with the screen off)
// and does all the measuring. The main screen only sends it commands (start, stop, checkpoint).
class MeasurementService : LifecycleService() {

    companion object {
        // The commands the main screen can send to this service.
        const val ACTION_START = "com.twintech.netprobe.START"
        const val ACTION_STOP = "com.twintech.netprobe.STOP"
        const val ACTION_CHECKPOINT = "com.twintech.netprobe.CHECKPOINT"
        const val ACTION_MARK = "com.twintech.netprobe.MARK"
        const val EXTRA_POINT = "point"
        const val EXTRA_NOTE = "note"
        private const val CHANNEL = "run"
        private const val NOTIF_ID = 1
        // Stop waiting for the network to come back after 3 minutes (180,000 ms).
        private const val RECOVERY_LIMIT_MS = 180_000L

        // Helper used by the main screen to send a command to this service.
        fun send(ctx: Context, action: String, extras: Intent.() -> Unit = {}) {
            val i = Intent(ctx, MeasurementService::class.java).setAction(action).apply(extras)
            // "Start" must launch it as a foreground service so Android does not kill it.
            if (action == ACTION_START) ContextCompat.startForegroundService(ctx, i)
            else ctx.startService(i)
        }

        // Folder where the CSV files are saved: Android/data/com.twintech.netprobe/files/logs
        fun logDir(ctx: Context): File = File(ctx.getExternalFilesDir(null), "logs")
    }

    // The helper objects. "lateinit" = they are created later, when the run starts.
    private lateinit var config: RunConfig          // settings from the main screen
    private lateinit var runId: String              // unique name for this walk
    private lateinit var logger: CsvLogger          // writes the CSV file
    private lateinit var signal: SignalReader       // reads Wi-Fi and mobile signal
    private lateinit var location: LocationTagger   // reads GPS position
    private lateinit var watcher: NetworkWatcher    // picks the network and spots drops
    private lateinit var probe: NetworkProbe        // measures latency and speed
    private var operator: String? = null

    private var running = false
    private var loopJob: Job? = null        // the repeating 5-second sampling task
    private var recoveryJob: Job? = null    // the task that times how long the network takes to come back
    private var wakeLock: PowerManager.WakeLock? = null   // keeps the CPU awake with the screen off

    // Current checkpoint number (0 = no checkpoint tapped yet).
    @Volatile private var pointId = 0
    @Volatile private var recoveryStartMs = 0L
    @Volatile private var recoveryCause = ""

    // Android calls this every time the main screen sends a command.
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        when (intent?.action) {
            ACTION_START -> startRun()
            ACTION_STOP -> stopRun()
            ACTION_CHECKPOINT -> if (running) checkpoint(intent.getIntExtra(EXTRA_POINT, 0))
            ACTION_MARK -> if (running) logEvent("manual_mark", intent.getStringExtra(EXTRA_NOTE) ?: "")
            else -> if (!running) stopSelf()
        }
        // If Android kills the service, do not restart it automatically.
        return START_NOT_STICKY
    }

    // If the service is closed while recording, stop the run properly (closes the CSV file).
    override fun onDestroy() {
        if (running) stopRun()
        super.onDestroy()
    }

    // ---------------------------------------------------------------- run lifecycle

    // Called when the user presses "Start recording".
    private fun startRun() {
        if (running) return
        // Show the "NetProbe measuring" notification. This keeps the service alive in the background.
        startForeground(
            NOTIF_ID, notification("Starting…"),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION,
        )
        config = Prefs.load(this)
        // Build the file name, e.g. A15_wifi_peak_r1_20261123_204559.csv
        val stamp = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date())
        runId = "${config.phoneLabel}_${stamp}"
        val name = "${config.phoneLabel}_${config.mode.key}_${config.period}_r${config.repetition}_$stamp.csv"
        logger = CsvLogger(File(logDir(this), name))

        // Create and start all the helpers.
        signal = SignalReader(this).also { it.start() }
        location = LocationTagger(this).also { it.start() }
        operator = signal.operatorName()
        probe = NetworkProbe(config.serverUrl, config.phoneLabel, runId)
        // The watcher calls onNetworkEvent() whenever the network drops or switches.
        watcher = NetworkWatcher(this, config.mode, ::onNetworkEvent).also { it.start() }

        // Keep the CPU running for up to 3 hours, even when the screen turns off.
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "NetProbe:run")
            .apply { acquire(3 * 60 * 60 * 1000L) }

        running = true
        pointId = 0
        // Tell the screen a new run has started.
        RunState.update {
            LiveStatus(
                running = true, startedAtMs = System.currentTimeMillis(), fileName = name,
                mode = config.mode,
            )
        }
        logEvent("run_start", "server=${config.serverUrl} interval=${config.intervalSec}s " +
            "dl=${config.downloadKb}KB every ${config.downloadEvery}")
        // Start the sampling loop on a background thread (IO), so the screen never freezes.
        loopJob = lifecycleScope.launch(Dispatchers.IO) { sampleLoop() }
    }

    // Called when the user presses "Stop recording". Stops everything and closes the file.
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

    // Repeats forever until the run stops: take a sample, then wait until the next 5-second mark.
    private suspend fun kotlinx.coroutines.CoroutineScope.sampleLoop() {
        val intervalMs = config.intervalSec * 1000L
        var next = SystemClock.elapsedRealtime()
        // seq = sample number (1, 2, 3 ...). Also sent to the server so both logs can be matched.
        var seq = 0L
        while (isActive) {
            seq++
            takeSample(seq)
            next += intervalMs
            val wait = next - SystemClock.elapsedRealtime()
            // If the sample took longer than 5 s, start the next one right away
            // (do not try to "catch up" with several quick samples).
            if (wait > 0) delay(wait) else next = SystemClock.elapsedRealtime() // overran: no burst
        }
    }

    // Takes ONE sample: read signal + location, test latency and speed, write a CSV row.
    private fun takeSample(seq: Long) {
        val t0 = SystemClock.elapsedRealtime()
        // Step 1: fill in run info, signal and location.
        val row = snapshot("sample")
        row.seq = seq
        // Step 2: ask the watcher which network to test.
        when (val target = watcher.resolve()) {
            // The wanted network is not available: log an error, do not use the other network.
            is NetworkWatcher.Target.Unavailable -> {
                row.networkType = "NONE"
                row.error = "no_${config.mode.key}_network"
            }
            is NetworkWatcher.Target.Ready -> {
                row.networkType = target.transport
                // Step 3: latency test (3 pings, keep the median).
                val lat = probe.latency(target.network, seq)
                row.latencies = lat.samples
                row.latencyMs = lat.medianMs
                var err = lat.error
                // Step 4: download test. Runs every sample, or every N-th sample to save mobile data.
                if (config.downloadEvery <= 1 || (seq - 1) % config.downloadEvery == 0L) {
                    val dl = probe.download(target.network, config.downloadKb * 1024, seq)
                    row.downloadMbps = dl.mbps
                    row.downloadBytes = dl.bytes
                    row.downloadMs = dl.totalMs
                    row.ttfbMs = dl.ttfbMs
                    // Join the latency error and the download error into one text.
                    if (dl.error != null) err = listOfNotNull(err, "dl:${dl.error}").joinToString("; ")
                }
                row.error = err
            }
        }
        // How long this whole sample took.
        row.sampleMs = SystemClock.elapsedRealtime() - t0
        // If the user pressed Stop while we were measuring, throw this sample away.
        if (!running) return
        // Step 5: save the row and update the screen and the notification.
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
    // Creates a new row and fills everything except the latency/speed results.
    private fun snapshot(type: String): SampleRow {
        val row = SampleRow(rowType = type)
        // Run information.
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

        // Wi-Fi signal (only if connected to Wi-Fi).
        signal.readWifi()?.let {
            row.wifiRssi = it.rssi
            row.wifiLinkMbps = it.linkMbps
            row.wifiFreqMhz = it.freqMhz
            row.wifiStd = it.standard
            row.ssidHash = it.ssidHash
        }
        // Mobile signal.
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
        // Latest GPS position (if we have one).
        location.last?.let {
            row.lat = it.latitude
            row.lon = it.longitude
            row.accM = it.accuracy
            row.locAgeS = location.ageSeconds(it)
        }
        return row
    }

    // ---------------------------------------------------------------- events

    // The user tapped a checkpoint. All later samples get this checkpoint number
    // until the next tap. This is how we know WHERE each measurement was taken.
    private fun checkpoint(id: Int) {
        pointId = id
        RunState.update { it.copy(pointId = id) }
        logEvent("checkpoint", "$id ${Checkpoints.name(id)}")
    }

    // Writes an "event" row (checkpoint, drop, switch, recovery, start, stop ...) right away.
    private fun logEvent(event: String, detail: String, recoveryMs: Long? = null) {
        // Nothing to write to if the CSV file is not open yet.
        if (!::logger.isInitialized) return
        val row = snapshot("event")
        row.event = event
        row.eventDetail = detail
        row.recoveryMs = recoveryMs
        if (::watcher.isInitialized) {
            row.networkType = (watcher.resolve() as? NetworkWatcher.Target.Ready)?.transport ?: "NONE"
        }
        logger.write(row)
        // Show the event on the screen under "Last event".
        val label = "$event $detail".trim() + (recoveryMs?.let { " (${it} ms)" } ?: "")
        RunState.update { it.copy(lastEvent = label) }
    }

    // Called by the NetworkWatcher when the network changes.
    private fun onNetworkEvent(event: String, detail: String) {
        if (!running) return
        logEvent(event, detail)
        // If the connection dropped or switched, start timing how long it takes to come back.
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
        // Already timing a recovery: keep the first start time.
        if (recoveryJob?.isActive == true) return
        recoveryStartMs = SystemClock.elapsedRealtime()
        recoveryCause = cause
        recoveryJob = lifecycleScope.launch(Dispatchers.IO) {
            var attempt = 0L
            while (isActive) {
                val elapsed = SystemClock.elapsedRealtime() - recoveryStartMs
                // Gave up after 3 minutes: log a timeout.
                if (elapsed > RECOVERY_LIMIT_MS) {
                    logEvent("recovery_timeout", recoveryCause, elapsed)
                    return@launch
                }
                val target = watcher.resolve()
                if (target is NetworkWatcher.Target.Ready) {
                    try {
                        // Try one quick ping. Negative seq numbers mark these as recovery pings.
                        probe.head(target.network, -(++attempt), timeoutMs = 1500)
                        // It worked: the network is back. Log how long it took.
                        logEvent(
                            "recovered", recoveryCause,
                            SystemClock.elapsedRealtime() - recoveryStartMs,
                        )
                        return@launch
                    } catch (_: Exception) {
                        // Ping failed: still down, try again.
                    }
                }
                // Wait a quarter of a second, then try again.
                delay(250)
            }
        }
    }

    // ---------------------------------------------------------------- notification

    // Builds the notification shown while recording. Tapping it opens the app.
    private fun notification(text: String): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        // Android needs a notification "channel" to exist first; create it once.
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

    // Updates the notification text after each sample,
    // e.g. "P3 · WIFI · -72 dBm · 40 ms · 4.4 Mbps"
    private fun updateNotification(r: SampleRow) {
        val text = "P${r.pointId} · ${r.networkType} · ${r.signalDbm ?: "-"} dBm · " +
            "${r.latencyMs?.let { "%.0f".format(it) } ?: "-"} ms · " +
            "${r.downloadMbps?.let { "%.1f".format(it) } ?: "-"} Mbps"
        getSystemService(NotificationManager::class.java).notify(NOTIF_ID, notification(text))
    }
}
