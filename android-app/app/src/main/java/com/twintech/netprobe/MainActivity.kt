package com.twintech.netprobe

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import android.widget.EditText
import android.widget.GridLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.ColorRes
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.isVisible
import androidx.core.view.updatePadding
import androidx.core.widget.TextViewCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.google.android.material.button.MaterialButton
import com.google.android.material.button.MaterialButtonToggleGroup
import com.google.android.material.card.MaterialCardView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.Locale

// The main (and only) screen of the app.
// It shows the settings form, the start/stop button, the 8 checkpoint buttons and the live results.
// It does NOT measure anything itself: it sends commands to MeasurementService and
// redraws the screen whenever RunState changes.
class MainActivity : AppCompatActivity() {

    /** One of the four big tiles at the top. */
    private class Metric(root: View) {
        val label: TextView = root.findViewById(R.id.mLabel)
        val value: TextView = root.findViewById(R.id.mValue)
        val unit: TextView = root.findViewById(R.id.mUnit)
        val sub: TextView = root.findViewById(R.id.mSub)
        val bars: SignalBarsView = root.findViewById(R.id.mBars)
    }

    /** A label / value row in the "Live details" card. */
    private class Detail(root: View, label: String) {
        val value: TextView = root.findViewById(R.id.dValue)
        init { root.findViewById<TextView>(R.id.dLabel).text = label }
    }

    // One checkpoint button in the grid (the card, its number badge and its name).
    private class CheckpointTile(val card: MaterialCardView, val badge: TextView, val name: TextView)

    // References to everything on the screen. They are connected in bindViews().
    private lateinit var statusChip: TextView
    private lateinit var mSignal: Metric
    private lateinit var mNetwork: Metric
    private lateinit var mLatency: Metric
    private lateinit var mSpeed: Metric
    private lateinit var elapsed: TextView
    private lateinit var samples: TextView
    private lateinit var errors: TextView
    private lateinit var currentPoint: TextView
    private lateinit var runSummary: TextView
    private lateinit var dWifi: Detail
    private lateinit var dCell: Detail
    private lateinit var dLocation: Detail
    private lateinit var dProbe: Detail
    private lateinit var dEvent: Detail
    private lateinit var dError: Detail
    private lateinit var setupCard: View
    private lateinit var serverUrl: EditText
    private lateinit var phoneLabel: EditText
    private lateinit var modeGroup: MaterialButtonToggleGroup
    private lateinit var periodGroup: MaterialButtonToggleGroup
    private lateinit var repetition: EditText
    private lateinit var interval: EditText
    private lateinit var downloadKb: EditText
    private lateinit var downloadEvery: EditText
    private lateinit var logsInfo: TextView
    private lateinit var startStop: MaterialButton
    private lateinit var markEvent: MaterialButton
    private val tiles = mutableListOf<CheckpointTile>()

    // Permissions the app asks the user for before a run:
    // location (to tag samples), phone state (to tell 4G from 5G), notifications.
    private val permissions = arrayOf(
        Manifest.permission.ACCESS_FINE_LOCATION,
        Manifest.permission.ACCESS_COARSE_LOCATION,
        Manifest.permission.READ_PHONE_STATE,
        Manifest.permission.POST_NOTIFICATIONS,
    )

    // Shows Android's permission popup. The code inside runs after the user answers.
    private val permissionLauncher =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { res ->
            // Which permissions were refused (notifications are optional, so they are ignored).
            val missing = res.filterValues { !it }.keys.filter { it != Manifest.permission.POST_NOTIFICATIONS }
            val hasLocation = ContextCompat.checkSelfPermission(
                this, Manifest.permission.ACCESS_FINE_LOCATION
            ) == PackageManager.PERMISSION_GRANTED
            // All allowed: start. No location: cannot start. Something else missing: ask the user.
            if (missing.isEmpty()) startRun()
            else if (!hasLocation) AlertDialog.Builder(this)
                // The foreground service is of type "location"; Android 14+ refuses to start it
                // without location permission, so a run cannot start without it.
                .setTitle("Location permission required")
                .setMessage("NetProbe needs precise location to tag samples and to keep running " +
                    "during a walk. Grant it in Settings → Apps → TwinTech NetProbe.")
                .setPositiveButton("OK", null)
                .show()
            else AlertDialog.Builder(this)
                .setTitle("Some permissions missing")
                .setMessage(
                    "Phone state is needed to tell 4G from 5G. " +
                        "Missing: ${missing.joinToString { it.substringAfterLast('.') }}"
                )
                .setPositiveButton("Start anyway") { _, _ -> startRun() }
                .setNegativeButton("Cancel", null)
                .show()
        }

    // Runs when the screen is first opened: load the layout, build the buttons, fill the form.
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        applyInsets()
        bindViews()
        buildCheckpointGrid()
        fillForm(Prefs.load(this))

        // What each button does when tapped.
        // The big button is "Start" when idle and "Stop" while recording.
        startStop.setOnClickListener {
            if (RunState.status.value.running) confirmStop() else requestPermissionsThenStart()
        }
        markEvent.setOnClickListener { markManualEvent() }
        findViewById<MaterialButton>(R.id.testServer).setOnClickListener { testServer() }
        findViewById<MaterialButton>(R.id.shareLogs).setOnClickListener { shareLogs() }

        // While the screen is visible: redraw it every time the service posts a new status,
        // and update the elapsed-time clock once per second.
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch { RunState.status.collect { render(it) } }
                launch {
                    while (true) { // keeps the elapsed clock ticking
                        delay(1000)
                        renderClock(RunState.status.value)
                    }
                }
            }
        }
    }

    // Each time the user comes back to the screen, refresh the "saved logs" text.
    override fun onResume() {
        super.onResume()
        refreshLogsInfo()
    }

    /** Android 15 draws edge-to-edge: pad the content for the status bar, the bottom bar for the nav bar. */
    private fun applyInsets() {
        val root = findViewById<View>(R.id.root)
        val bottomBar = findViewById<View>(R.id.bottomBar)
        val barBottom = bottomBar.paddingBottom
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime())
            v.updatePadding(left = bars.left, top = bars.top, right = bars.right)
            bottomBar.updatePadding(bottom = barBottom + maxOf(bars.bottom, ime.bottom))
            insets
        }
    }

    // Connects each variable above to its view in the layout file (activity_main.xml).
    private fun bindViews() {
        statusChip = findViewById(R.id.statusChip)
        mSignal = Metric(findViewById(R.id.metricSignal))
        mNetwork = Metric(findViewById(R.id.metricNetwork))
        mLatency = Metric(findViewById(R.id.metricLatency))
        mSpeed = Metric(findViewById(R.id.metricSpeed))
        mSignal.label.text = "Signal"
        mNetwork.label.text = "Network"
        mLatency.label.text = "Latency"
        mSpeed.label.text = "Download"
        mSignal.bars.isVisible = true
        mSignal.bars.inactiveColor = color(R.color.outline_strong)

        elapsed = findViewById(R.id.elapsed)
        samples = findViewById(R.id.samples)
        errors = findViewById(R.id.errors)
        currentPoint = findViewById(R.id.currentPoint)
        runSummary = findViewById(R.id.runSummary)

        dWifi = Detail(findViewById(R.id.dWifi), "Wi-Fi")
        dCell = Detail(findViewById(R.id.dCell), "Cellular")
        dLocation = Detail(findViewById(R.id.dLocation), "Location")
        dProbe = Detail(findViewById(R.id.dProbe), "Sample")
        dEvent = Detail(findViewById(R.id.dEvent), "Last event")
        dError = Detail(findViewById(R.id.dError), "Last error")

        setupCard = findViewById(R.id.setupCard)
        serverUrl = findViewById(R.id.serverUrl)
        phoneLabel = findViewById(R.id.phoneLabel)
        modeGroup = findViewById(R.id.modeGroup)
        periodGroup = findViewById(R.id.periodGroup)
        repetition = findViewById(R.id.repetition)
        interval = findViewById(R.id.interval)
        downloadKb = findViewById(R.id.downloadKb)
        downloadEvery = findViewById(R.id.downloadEvery)
        logsInfo = findViewById(R.id.logsInfo)
        startStop = findViewById(R.id.startStop)
        markEvent = findViewById(R.id.markEvent)
    }

    // ---------------------------------------------------------------- setup form

    // Puts the saved settings into the form fields.
    private fun fillForm(c: RunConfig) {
        serverUrl.setText(c.serverUrl)
        phoneLabel.setText(c.phoneLabel)
        modeGroup.check(
            when (c.mode) {
                ProbeMode.WIFI -> R.id.modeWifi
                ProbeMode.CELLULAR -> R.id.modeCell
                ProbeMode.AUTO -> R.id.modeAuto
            }
        )
        periodGroup.check(
            when (c.period) {
                "peak" -> R.id.periodPeak
                "offpeak" -> R.id.periodOff
                else -> R.id.periodTest
            }
        )
        repetition.setText(c.repetition.toString())
        interval.setText(c.intervalSec.toString())
        downloadKb.setText(c.downloadKb.toString())
        downloadEvery.setText(c.downloadEvery.toString())
    }

    // Reads what the user typed in the form and turns it into a RunConfig.
    // Bad or empty input is replaced with a safe default.
    private fun readForm(): RunConfig {
        // Reads a number from a text box; uses "def" if empty, and never less than "min".
        fun EditText.int(def: Int, min: Int) = (text.toString().trim().toIntOrNull() ?: def).coerceAtLeast(min)
        val label = phoneLabel.text.toString().trim().replace(Regex("[^A-Za-z0-9-]"), "")
        return RunConfig(
            // Add "http://" if the user forgot it.
            serverUrl = serverUrl.text.toString().trim().let {
                if (it.startsWith("http://") || it.startsWith("https://")) it else "http://$it"
            },
            phoneLabel = label.ifEmpty { Prefs.defaultPhoneLabel() },
            mode = when (modeGroup.checkedButtonId) {
                R.id.modeCell -> ProbeMode.CELLULAR
                R.id.modeAuto -> ProbeMode.AUTO
                else -> ProbeMode.WIFI
            },
            period = when (periodGroup.checkedButtonId) {
                R.id.periodPeak -> "peak"
                R.id.periodOff -> "offpeak"
                else -> "test"
            },
            repetition = repetition.int(1, 1),
            intervalSec = interval.int(5, 1),
            downloadKb = downloadKb.int(1024, 16),
            downloadEvery = downloadEvery.int(1, 1),
        )
    }

    // ---------------------------------------------------------------- run control

    // Start button: save the settings, ask for any missing permissions, then start the run.
    private fun requestPermissionsThenStart() {
        Prefs.save(this, readForm())
        val missing = permissions.filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isEmpty()) startRun() else permissionLauncher.launch(missing.toTypedArray())
    }

    // Tells the background service to start measuring.
    private fun startRun() {
        MeasurementService.send(this, MeasurementService.ACTION_START)
    }

    // Stop button: ask "are you sure?" first, so a walk is not stopped by accident.
    private fun confirmStop() {
        AlertDialog.Builder(this)
            .setTitle("Stop recording?")
            .setMessage("The CSV file for this walk will be closed.")
            .setPositiveButton("Stop") { _, _ ->
                MeasurementService.send(this, MeasurementService.ACTION_STOP)
                lifecycleScope.launch { delay(500); refreshLogsInfo() }
            }
            .setNegativeButton("Keep recording", null)
            .show()
    }

    // Creates the 8 checkpoint buttons in a grid of 2 columns x 4 rows.
    private fun buildCheckpointGrid() {
        val grid = findViewById<GridLayout>(R.id.checkpointGrid)
        val gap = (8 * resources.displayMetrics.density).toInt()
        Checkpoints.names.forEachIndexed { i, name ->
            val id = i + 1
            val card = layoutInflater.inflate(R.layout.item_checkpoint, grid, false) as MaterialCardView
            val tile = CheckpointTile(card, card.findViewById(R.id.cpBadge), card.findViewById(R.id.cpName))
            tile.badge.text = id.toString()
            tile.name.text = name
            card.setOnClickListener { onCheckpoint(id) }
            val col = i % 2
            val lp = GridLayout.LayoutParams(
                GridLayout.spec(i / 2),
                GridLayout.spec(col, 1f),
            ).apply {
                width = 0
                height = card.layoutParams.height
                setMargins(if (col == 0) 0 else gap / 2, 0, if (col == 0) gap / 2 else 0, gap)
            }
            grid.addView(card, lp)
            tiles += tile
        }
    }

    // A checkpoint button was tapped: tell the service which checkpoint we are at now.
    private fun onCheckpoint(id: Int) {
        if (!RunState.status.value.running) {
            Toast.makeText(this, "Start recording first", Toast.LENGTH_SHORT).show()
            return
        }
        MeasurementService.send(this, MeasurementService.ACTION_CHECKPOINT) {
            putExtra(MeasurementService.EXTRA_POINT, id)
        }
    }

    // "Mark event" button: lets the user type a note (e.g. "lift door closed") into the log.
    private fun markManualEvent() {
        if (!RunState.status.value.running) {
            Toast.makeText(this, "Start recording first", Toast.LENGTH_SHORT).show()
            return
        }
        val input = EditText(this).apply { hint = "Note (optional)" }
        AlertDialog.Builder(this)
            .setTitle("Mark event")
            .setView(input)
            .setPositiveButton("Log") { _, _ ->
                MeasurementService.send(this, MeasurementService.ACTION_MARK) {
                    putExtra(MeasurementService.EXTRA_NOTE, input.text.toString())
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    // "Test server connection" button: does one quick latency test and a 256 KB download,
    // then shows the result in a popup. Runs in the background so the screen does not freeze.
    private fun testServer() {
        val c = readForm()
        Prefs.save(this, c)
        val probe = NetworkProbe(c.serverUrl, c.phoneLabel, "conn_test")
        Toast.makeText(this, "Testing ${c.serverUrl} …", Toast.LENGTH_SHORT).show()
        lifecycleScope.launch {
            val (ok, msg) = withContext(Dispatchers.IO) {
                try {
                    val lat = probe.latency(null, 0)
                    val dl = probe.download(null, 256 * 1024, 0)
                    if (lat.medianMs == null) false to "Server unreachable.\n\n${lat.error}"
                    else true to "Latency  ${fmt(lat.medianMs, 1)} ms\n256 KB download  " +
                        (dl.mbps?.let { "${fmt(it, 1)} Mbps" } ?: "failed (${dl.error})")
                } catch (e: Exception) {
                    false to "Error: ${NetworkProbe.shortError(e)}"
                }
            }
            AlertDialog.Builder(this@MainActivity)
                .setTitle(if (ok) "Server reachable" else "Connection failed")
                .setMessage(msg)
                .setPositiveButton("OK", null).show()
        }
    }

    // ---------------------------------------------------------------- logs

    // All saved CSV files, newest first.
    private fun logFiles() =
        MeasurementService.logDir(this).listFiles { f -> f.name.endsWith(".csv") }
            ?.sortedByDescending { it.lastModified() }.orEmpty()

    // Shows how many walk files are saved and their total size.
    private fun refreshLogsInfo() {
        val files = logFiles()
        val kb = files.sumOf { it.length() } / 1024
        logsInfo.text = if (files.isEmpty()) "No walks recorded yet."
        else "${files.size} walk file(s) · $kb KB\nLatest: ${files.first().name}"
    }

    // "Share / back up" button: opens Android's share menu (Drive, email, Quick Share ...)
    // with all CSV files attached.
    private fun shareLogs() {
        val files = logFiles()
        if (files.isEmpty()) {
            Toast.makeText(this, "No logs yet", Toast.LENGTH_SHORT).show()
            return
        }
        val uris = ArrayList<Uri>(files.map {
            FileProvider.getUriForFile(this, "$packageName.fileprovider", it)
        })
        val send = Intent(Intent.ACTION_SEND_MULTIPLE).apply {
            type = "text/csv"
            putParcelableArrayListExtra(Intent.EXTRA_STREAM, uris)
            putExtra(Intent.EXTRA_SUBJECT, "NetProbe logs (${files.size})")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        startActivity(Intent.createChooser(send, "Back up ${files.size} CSV file(s)"))
    }

    // ---------------------------------------------------------------- rendering

    // Redraws the whole screen from the latest status. Called every time the status changes.
    private fun render(s: LiveStatus) {
        // Keep the screen on while recording.
        if (s.running) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        // Status chip + main button
        val (chipText, chipColor) = when {
            s.running -> "Recording" to R.color.bad
            s.startedAtMs != 0L -> "Stopped" to R.color.text_muted
            else -> "Idle" to R.color.text_muted
        }
        statusChip.text = chipText
        statusChip.setTextColor(color(chipColor))
        TextViewCompat.setCompoundDrawableTintList(statusChip, ColorStateList.valueOf(color(chipColor)))

        startStop.text = if (s.running) "Stop recording" else "Start recording"
        startStop.backgroundTintList =
            ColorStateList.valueOf(color(if (s.running) R.color.bad else R.color.primary))
        // Hide the settings form while recording so they cannot be changed mid-walk.
        setupCard.isVisible = !s.running
        markEvent.isEnabled = s.running

        // Checkpoint tiles
        // The current checkpoint is highlighted; the others are plain.
        tiles.forEachIndexed { i, t ->
            val active = s.running && s.pointId == i + 1
            t.card.setCardBackgroundColor(color(if (active) R.color.primary_soft else R.color.surface_alt))
            t.card.strokeColor = color(if (active) R.color.primary else R.color.outline)
            t.card.strokeWidth = dp(if (active) 2 else 1)
            t.badge.backgroundTintList =
                ColorStateList.valueOf(color(if (active) R.color.primary else R.color.outline))
            t.badge.setTextColor(color(if (active) R.color.on_primary else R.color.text))
            t.card.alpha = if (s.running) 1f else 0.6f
        }

        // Session card
        renderClock(s)
        samples.text = s.samples.toString()
        errors.text = s.failedSamples.toString()
        errors.setTextColor(color(if (s.failedSamples > 0) R.color.warn else R.color.text))
        currentPoint.text = if (s.pointId == 0) {
            if (s.running) "Tap checkpoint 1 to begin the route" else "No checkpoint yet"
        } else "Checkpoint ${s.pointId} · ${Checkpoints.name(s.pointId)}"
        runSummary.text = if (s.running || s.startedAtMs != 0L) {
            val c = Prefs.load(this)
            "${s.mode.label} · ${periodLabel(c.period)} · Rep ${c.repetition} · ${c.phoneLabel}"
        } else "Configure the run below, then start recording."

        renderMetrics(s.last)

        // "Live details" card: one line each for Wi-Fi, mobile, location, last sample, event, error.
        val r = s.last
        dWifi.value.text = r?.wifiRssi?.let {
            listOfNotNull(
                "$it dBm",
                r.wifiLinkMbps?.let { l -> "$l Mbps link" },
                r.wifiFreqMhz?.let { f -> "${fmt(f / 1000.0, 1)} GHz" },
                r.wifiStd,
            ).joinToString(" · ")
        } ?: if (r == null) "—" else "Not connected"
        dCell.value.text = r?.let {
            listOfNotNull(
                it.cellDbm?.let { d -> "$d dBm" },
                it.cellLevel?.let { l -> "level $l/4" },
                it.cellGen,
            ).joinToString(" · ").ifEmpty { "No signal" }
        } ?: "—"
        dLocation.value.text = r?.let {
            it.lat?.let { lat ->
                "${fmt(lat, 5)}, ${fmt(it.lon ?: 0.0, 5)} · ±${fmt((it.accM ?: 0f).toDouble(), 0)} m"
            } ?: "Waiting for GPS fix"
        } ?: "—"
        dProbe.value.text = r?.let { "#${it.seq} via ${it.networkType ?: "—"} · took ${it.sampleMs} ms" } ?: "—"
        dEvent.value.text = s.lastEvent ?: "—"
        dError.value.text = s.lastError ?: "None"
        dError.value.setTextColor(color(if (s.lastError != null) R.color.warn else R.color.text))
    }

    // Shows how long the run has been going, as mm:ss (or h:mm:ss after an hour).
    private fun renderClock(s: LiveStatus) {
        if (s.startedAtMs == 0L) {
            elapsed.text = "00:00"
            return
        }
        if (!s.running) return
        val sec = (System.currentTimeMillis() - s.startedAtMs) / 1000
        elapsed.text = if (sec >= 3600)
            String.format(Locale.US, "%d:%02d:%02d", sec / 3600, (sec / 60) % 60, sec % 60)
        else String.format(Locale.US, "%02d:%02d", sec / 60, sec % 60)
    }

    // Fills the 4 big tiles at the top (Signal, Network, Latency, Download) from the latest sample.
    private fun renderMetrics(r: SampleRow?) {
        // No sample yet: show dashes.
        if (r == null) {
            listOf(mSignal, mNetwork, mLatency, mSpeed).forEach {
                it.value.text = "—"; it.unit.text = ""; it.sub.text = "waiting"
                it.value.setTextColor(color(R.color.text))
            }
            mSignal.bars.level = 0
            return
        }
        val onWifi = r.networkType == "WIFI"

        // Signal
        val sig = r.signalDbm
        mSignal.value.text = sig?.toString() ?: "—"
        mSignal.unit.text = if (sig != null) "dBm" else ""
        mSignal.sub.text = if (onWifi) "Wi-Fi RSSI" else "Cellular RSRP"
        // Colour: Wi-Fi green at -60 dBm or better, red below -70.
        // Mobile green at -90 dBm or better, red below -105.
        val sigQ = when {
            sig == null -> null
            onWifi -> grade(sig.toDouble(), -60.0, -70.0, higherIsBetter = true)
            else -> grade(sig.toDouble(), -90.0, -105.0, higherIsBetter = true)
        }
        mSignal.value.setTextColor(color(sigQ ?: R.color.text))
        // Number of signal bars: for Wi-Fi worked out from dBm, for mobile taken from Android.
        mSignal.bars.level = when {
            sig == null -> 0
            onWifi -> when { sig > -55 -> 4; sig > -65 -> 3; sig > -75 -> 2; sig > -85 -> 1; else -> 0 }
            else -> r.cellLevel ?: 0
        }
        mSignal.bars.activeColor = color(sigQ ?: R.color.text_muted)

        // Network
        mNetwork.value.text = when (r.networkType) {
            "WIFI" -> "Wi-Fi"
            "CELLULAR" -> r.cellGen ?: "Mobile"
            "NONE", null -> "Offline"
            else -> r.networkType
        }
        mNetwork.value.setTextColor(color(if (r.networkType == "NONE") R.color.bad else R.color.text))
        mNetwork.unit.text = ""
        mNetwork.sub.text = when {
            onWifi -> listOfNotNull(
                r.wifiFreqMhz?.let { if (it >= 5900) "6 GHz" else if (it >= 4900) "5 GHz" else "2.4 GHz" },
                r.wifiStd,
            ).joinToString(" · ").ifEmpty { "connected" }
            r.networkType == "CELLULAR" -> r.operator ?: "cellular"
            else -> "no probe network"
        }

        // Latency
        val lat = r.latencyMs
        mLatency.value.text = lat?.let { fmt(it, if (it < 10) 1 else 0) } ?: "—"
        mLatency.unit.text = if (lat != null) "ms" else ""
        mLatency.sub.text = "median of " + r.latencies.joinToString(" / ") { it?.let { v -> fmt(v, 0) } ?: "×" }
        // Colour: green at 50 ms or less, red above 150 ms.
        mLatency.value.setTextColor(color(lat?.let { grade(it, 50.0, 150.0, higherIsBetter = false) } ?: R.color.text))

        // Download
        val sp = r.downloadMbps
        mSpeed.value.text = sp?.let { fmt(it, if (it < 10) 2 else 1) } ?: "—"
        mSpeed.unit.text = if (sp != null) "Mbps" else ""
        mSpeed.sub.text = r.downloadMs?.let { "${(r.downloadBytes ?: 0) / 1024} KB in $it ms" } ?: "skipped"
        // Colour: green at 10 Mbps or more, red below 2 Mbps.
        mSpeed.value.setTextColor(color(sp?.let { grade(it, 10.0, 2.0, higherIsBetter = true) } ?: R.color.text))
    }

    /** Traffic-light colour for a value: good / warn / bad. */
    // Returns green, orange or red depending on which side of the "good" and "ok" limits v is.
    @ColorRes
    private fun grade(v: Double, good: Double, ok: Double, higherIsBetter: Boolean): Int =
        if (higherIsBetter) when {
            v >= good -> R.color.good
            v >= ok -> R.color.warn
            else -> R.color.bad
        } else when {
            v <= good -> R.color.good
            v <= ok -> R.color.warn
            else -> R.color.bad
        }

    private fun periodLabel(p: String) = when (p) {
        "peak" -> "Peak"
        "offpeak" -> "Off-peak"
        else -> "Test"
    }

    // Small helpers: get a colour, convert dp to pixels, format a number with d decimals.
    private fun color(@ColorRes id: Int) = ContextCompat.getColor(this, id)
    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()
    private fun fmt(v: Double, d: Int) = String.format(Locale.US, "%.${d}f", v)
}
