package com.twintech.netprobe

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update

/** What the live view shows. Written by the service, observed by the activity. */
// A snapshot of the current run: is it running, how many samples, the latest row, etc.
data class LiveStatus(
    val running: Boolean = false,
    val startedAtMs: Long = 0,
    val samples: Int = 0,
    val fileName: String? = null,
    val mode: ProbeMode = ProbeMode.WIFI,
    val pointId: Int = 0,
    val last: SampleRow? = null,
    val lastEvent: String? = null,
    val lastError: String? = null,
    val failedSamples: Int = 0,
)

// Shared "notice board" between the background service and the screen.
// The service posts new status here; the screen watches it and redraws when it changes.
object RunState {
    // The private version can be changed; the public one is read-only for the screen.
    private val _status = MutableStateFlow(LiveStatus())
    val status: StateFlow<LiveStatus> = _status

    // Changes the status safely, e.g. update { it.copy(samples = it.samples + 1) }
    fun update(f: (LiveStatus) -> LiveStatus) = _status.update(f)
}
