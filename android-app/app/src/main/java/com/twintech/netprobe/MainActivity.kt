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
import android.widget.LinearLayout
import android.widget.RadioGroup
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.google.android.material.button.MaterialButton
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.Locale

class MainActivity : AppCompatActivity() {

    private lateinit var statusLine: TextView
    private lateinit var fileLine: TextView
    private lateinit var liveView: TextView
    private lateinit var startStop: MaterialButton
    private lateinit var serverUrl: EditText
    private lateinit var phoneLabel: EditText
    private lateinit var modeGroup: RadioGroup
    private lateinit var periodGroup: RadioGroup
    private lateinit var repetition: EditText
    private lateinit var interval: EditText
    private lateinit var downloadKb: EditText
    private lateinit var downloadEvery: EditText
    private lateinit var setupGroup: LinearLayout
    private lateinit var logsInfo: TextView
    private val checkpointButtons = mutableListOf<MaterialButton>()

    private val permissions = arrayOf(
        Manifest.permission.ACCESS_FINE_LOCATION,
        Manifest.permission.ACCESS_COARSE_LOCATION,
        Manifest.permission.READ_PHONE_STATE,
        Manifest.permission.POST_NOTIFICATIONS,
    )

    private val permissionLauncher =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { res ->
            val missing = res.filterValues { !it }.keys.filter { it != Manifest.permission.POST_NOTIFICATIONS }
            val hasLocation = ContextCompat.checkSelfPermission(
                this, Manifest.permission.ACCESS_FINE_LOCATION
            ) == PackageManager.PERMISSION_GRANTED
            if (missing.isEmpty()) startRun()
            else if (!hasLocation) AlertDialog.Builder(this)
                // The foreground service is of type "location"; Android 14+ refuses to start it
                // without location permission, so a run cannot start without it.
                .setTitle("Location permission required")
                .setMessage("NetProbe needs precise location to tag samples and to run in the " +
                    "background during a walk. Grant it in Settings → Apps → TwinTech NetProbe.")
                .setPositiveButton("OK", null)
                .show()
            else AlertDialog.Builder(this)
                .setTitle("Permissions needed")
                .setMessage(
                    "Location is needed for lat/lon and for Wi-Fi details; phone state is needed " +
                        "for 4G/5G type. Missing: ${missing.joinToString { it.substringAfterLast('.') }}"
                )
                .setPositiveButton("Start anyway") { _, _ -> startRun() }
                .setNegativeButton("Cancel", null)
                .show()
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        statusLine = findViewById(R.id.statusLine)
        fileLine = findViewById(R.id.fileLine)
        liveView = findViewById(R.id.liveView)
        startStop = findViewById(R.id.startStop)
        serverUrl = findViewById(R.id.serverUrl)
        phoneLabel = findViewById(R.id.phoneLabel)
        modeGroup = findViewById(R.id.modeGroup)
        periodGroup = findViewById(R.id.periodGroup)
        repetition = findViewById(R.id.repetition)
        interval = findViewById(R.id.interval)
        downloadKb = findViewById(R.id.downloadKb)
        downloadEvery = findViewById(R.id.downloadEvery)
        setupGroup = findViewById(R.id.setupGroup)
        logsInfo = findViewById(R.id.logsInfo)

        buildCheckpointGrid()
        fillForm(Prefs.load(this))

        startStop.setOnClickListener {
            if (RunState.status.value.running) confirmStop() else requestPermissionsThenStart()
        }
        findViewById<MaterialButton>(R.id.markEvent).setOnClickListener { markManualEvent() }
        findViewById<MaterialButton>(R.id.testServer).setOnClickListener { testServer() }
        findViewById<MaterialButton>(R.id.shareLogs).setOnClickListener { shareLogs() }

        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch { RunState.status.collect { render(it) } }
                launch {
                    while (true) { // refresh the elapsed-time clock
                        delay(1000)
                        render(RunState.status.value)
                    }
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        refreshLogsInfo()
    }

    // ---------------------------------------------------------------- setup form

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

    private fun readForm(): RunConfig {
        fun EditText.int(def: Int, min: Int) = (text.toString().trim().toIntOrNull() ?: def).coerceAtLeast(min)
        val label = phoneLabel.text.toString().trim().replace(Regex("[^A-Za-z0-9-]"), "")
        return RunConfig(
            serverUrl = serverUrl.text.toString().trim().let {
                if (it.startsWith("http://") || it.startsWith("https://")) it else "http://$it"
            },
            phoneLabel = label.ifEmpty { Prefs.defaultPhoneLabel() },
            mode = when (modeGroup.checkedRadioButtonId) {
                R.id.modeCell -> ProbeMode.CELLULAR
                R.id.modeAuto -> ProbeMode.AUTO
                else -> ProbeMode.WIFI
            },
            period = when (periodGroup.checkedRadioButtonId) {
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

    private fun requestPermissionsThenStart() {
        val c = readForm()
        Prefs.save(this, c)
        val missing = permissions.filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isEmpty()) startRun() else permissionLauncher.launch(missing.toTypedArray())
    }

    private fun startRun() {
        MeasurementService.send(this, MeasurementService.ACTION_START)
    }

    private fun confirmStop() {
        AlertDialog.Builder(this)
            .setTitle("Stop this run?")
            .setMessage("The CSV file will be closed.")
            .setPositiveButton("Stop") { _, _ ->
                MeasurementService.send(this, MeasurementService.ACTION_STOP)
                lifecycleScope.launch { delay(500); refreshLogsInfo() }
            }
            .setNegativeButton("Keep running", null)
            .show()
    }

    private fun buildCheckpointGrid() {
        val grid = findViewById<LinearLayout>(R.id.checkpointGrid)
        Checkpoints.names.chunked(2).forEachIndexed { rowIdx, pair ->
            val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
            pair.forEachIndexed { colIdx, name ->
                val id = rowIdx * 2 + colIdx + 1
                val b = MaterialButton(this).apply {
                    text = "$id · $name"
                    isAllCaps = false
                    minHeight = (56 * resources.displayMetrics.density).toInt()
                    setOnClickListener { onCheckpoint(id) }
                }
                row.addView(b, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                    marginEnd = if (colIdx == 0) (6 * resources.displayMetrics.density).toInt() else 0
                })
                checkpointButtons += b
            }
            grid.addView(row)
        }
    }

    private fun onCheckpoint(id: Int) {
        if (!RunState.status.value.running) {
            Toast.makeText(this, "Start a run first", Toast.LENGTH_SHORT).show()
            return
        }
        MeasurementService.send(this, MeasurementService.ACTION_CHECKPOINT) {
            putExtra(MeasurementService.EXTRA_POINT, id)
        }
    }

    private fun markManualEvent() {
        if (!RunState.status.value.running) return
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

    private fun testServer() {
        val c = readForm()
        Prefs.save(this, c)
        val probe = NetworkProbe(c.serverUrl, c.phoneLabel, "conn_test")
        Toast.makeText(this, "Testing ${c.serverUrl} …", Toast.LENGTH_SHORT).show()
        lifecycleScope.launch {
            val msg = withContext(Dispatchers.IO) {
                try {
                    val lat = probe.latency(null, 0)
                    val dl = probe.download(null, 256 * 1024, 0)
                    if (lat.medianMs == null) "Server unreachable: ${lat.error}"
                    else "OK · latency ${fmt(lat.medianMs, 1)} ms · 256 KB at " +
                        (dl.mbps?.let { "${fmt(it, 1)} Mbps" } ?: "failed (${dl.error})")
                } catch (e: Exception) {
                    "Error: ${NetworkProbe.shortError(e)}"
                }
            }
            AlertDialog.Builder(this@MainActivity).setTitle("Server test").setMessage(msg)
                .setPositiveButton("OK", null).show()
        }
    }

    // ---------------------------------------------------------------- logs

    private fun logFiles() =
        MeasurementService.logDir(this).listFiles { f -> f.name.endsWith(".csv") }
            ?.sortedByDescending { it.lastModified() }.orEmpty()

    private fun refreshLogsInfo() {
        val files = logFiles()
        val kb = files.sumOf { it.length() } / 1024
        logsInfo.text = "${files.size} log file(s), $kb KB\n${MeasurementService.logDir(this).absolutePath}"
    }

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

    // ---------------------------------------------------------------- live view

    private fun render(s: LiveStatus) {
        setupGroup.alpha = if (s.running) 0.4f else 1f
        setFormEnabled(!s.running)
        if (s.running) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        startStop.text = if (s.running) "Stop run" else "Start run"
        startStop.backgroundTintList = ColorStateList.valueOf(
            ContextCompat.getColor(this, if (s.running) R.color.stop else R.color.accent)
        )

        checkpointButtons.forEachIndexed { i, b ->
            val active = s.running && s.pointId == i + 1
            b.backgroundTintList = ColorStateList.valueOf(
                ContextCompat.getColor(this, if (active) R.color.accent else R.color.brand)
            )
            b.alpha = if (s.running) 1f else 0.5f
        }

        if (!s.running && s.startedAtMs == 0L) {
            statusLine.text = "Idle"
            fileLine.text = ""
            liveView.text = "Set up the run below, then press Start.\n" +
                "Tap a checkpoint each time you reach a marked point."
            return
        }

        val elapsed = (System.currentTimeMillis() - s.startedAtMs) / 1000
        statusLine.text = if (s.running)
            "● RUNNING  ${elapsed / 60}:${"%02d".format(elapsed % 60)}  ·  ${s.samples} samples"
        else "Stopped  ·  ${s.samples} samples"
        fileLine.text = s.fileName ?: ""

        val r = s.last
        val sb = StringBuilder()
        sb.appendLine("Checkpoint  ${if (s.pointId == 0) "— (none yet)" else "${s.pointId} · ${Checkpoints.name(s.pointId)}"}")
        sb.appendLine("Mode        ${s.mode.label}")
        if (r != null) {
            sb.appendLine("Probe net   ${r.networkType ?: "-"}")
            sb.appendLine(
                "Wi-Fi       " + (r.wifiRssi?.let {
                    "$it dBm · ${r.wifiLinkMbps ?: "-"} Mbps link · ${r.wifiFreqMhz ?: "-"} MHz"
                } ?: "not connected")
            )
            sb.appendLine(
                "Cellular    ${r.cellDbm?.let { "$it dBm" } ?: "-"} · level ${r.cellLevel ?: "-"} · ${r.cellGen ?: "-"}"
            )
            sb.appendLine(
                "Latency     ${r.latencyMs?.let { "${fmt(it, 1)} ms" } ?: "-"}  " +
                    "(${r.latencies.joinToString(", ") { it?.let { v -> fmt(v, 0) } ?: "x" }})"
            )
            sb.appendLine(
                "Download    ${r.downloadMbps?.let { "${fmt(it, 2)} Mbps" } ?: "-"}" +
                    (r.downloadMs?.let { "  (${(r.downloadBytes ?: 0) / 1024} KB in $it ms)" } ?: "")
            )
            sb.appendLine(
                "Location    " + (r.lat?.let {
                    "${fmt(it, 5)}, ${fmt(r.lon ?: 0.0, 5)} ±${fmt((r.accM ?: 0f).toDouble(), 0)} m"
                } ?: "no fix")
            )
            sb.appendLine("Sample took ${r.sampleMs ?: "-"} ms")
        } else {
            sb.appendLine("Waiting for first sample…")
        }
        sb.appendLine("Last event  ${s.lastEvent ?: "-"}")
        sb.append("Errors      ${s.failedSamples}" + (s.lastError?.let { " · last: $it" } ?: ""))
        liveView.text = sb.toString()
    }

    private fun setFormEnabled(enabled: Boolean) {
        fun walk(v: View) {
            v.isEnabled = enabled
            if (v is android.view.ViewGroup) for (i in 0 until v.childCount) walk(v.getChildAt(i))
        }
        walk(setupGroup)
    }

    private fun fmt(v: Double, d: Int) = String.format(Locale.US, "%.${d}f", v)
}
