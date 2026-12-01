package com.twintech.netprobe

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update

/** What the live view shows. Written by the service, observed by the activity. */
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

object RunState {
    private val _status = MutableStateFlow(LiveStatus())
    val status: StateFlow<LiveStatus> = _status

    fun update(f: (LiveStatus) -> LiveStatus) = _status.update(f)
}
