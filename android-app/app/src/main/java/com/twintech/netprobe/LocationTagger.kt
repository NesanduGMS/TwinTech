package com.twintech.netprobe

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.os.Looper
import android.os.SystemClock
import com.google.android.gms.location.LocationCallback
import com.google.android.gms.location.LocationRequest
import com.google.android.gms.location.LocationResult
import com.google.android.gms.location.LocationServices
import com.google.android.gms.location.Priority

/** Location tagger: keeps the latest fix from the fused provider (updates every 2 s). */
class LocationTagger(private val ctx: Context) {
    // Google's location service (mixes GPS, Wi-Fi and cell towers to find the position).
    private val client = LocationServices.getFusedLocationProviderClient(ctx)

    // The most recent position. Each sample just reads this value.
    @Volatile
    var last: Location? = null
        private set

    // Called by Android every time a new position is available.
    private val callback = object : LocationCallback() {
        override fun onLocationResult(result: LocationResult) {
            result.lastLocation?.let { last = it }
        }
    }

    // Starts asking for the position every 2 seconds (high accuracy).
    @SuppressLint("MissingPermission")
    fun start() {
        // Do nothing if the user did not allow location access.
        if (ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) !=
            PackageManager.PERMISSION_GRANTED
        ) return
        val req = LocationRequest.Builder(Priority.PRIORITY_HIGH_ACCURACY, 2000L)
            .setMinUpdateIntervalMillis(1000L)
            .build()
        client.requestLocationUpdates(req, callback, Looper.getMainLooper())
    }

    // Stops location updates at the end of the run (saves battery).
    fun stop() {
        client.removeLocationUpdates(callback)
    }

    /** Age of the last fix in seconds. */
    // Tells us how old the position is, so we know if it is fresh or stale.
    fun ageSeconds(loc: Location): Double =
        (SystemClock.elapsedRealtimeNanos() - loc.elapsedRealtimeNanos) / 1e9
}
