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
    private val client = LocationServices.getFusedLocationProviderClient(ctx)

    @Volatile
    var last: Location? = null
        private set

    private val callback = object : LocationCallback() {
        override fun onLocationResult(result: LocationResult) {
            result.lastLocation?.let { last = it }
        }
    }

    @SuppressLint("MissingPermission")
    fun start() {
        if (ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) !=
            PackageManager.PERMISSION_GRANTED
        ) return
        val req = LocationRequest.Builder(Priority.PRIORITY_HIGH_ACCURACY, 2000L)
            .setMinUpdateIntervalMillis(1000L)
            .build()
        client.requestLocationUpdates(req, callback, Looper.getMainLooper())
    }

    fun stop() {
        client.removeLocationUpdates(callback)
    }

    /** Age of the last fix in seconds. */
    fun ageSeconds(loc: Location): Double =
        (SystemClock.elapsedRealtimeNanos() - loc.elapsedRealtimeNanos) / 1e9
}
