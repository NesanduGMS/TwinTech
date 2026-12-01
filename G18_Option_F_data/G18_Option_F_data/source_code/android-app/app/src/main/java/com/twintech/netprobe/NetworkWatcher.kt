package com.twintech.netprobe

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest

/**
 * Two jobs:
 *  1. Holds the network the probes must use. In WIFI / CELLULAR mode it requests a network of
 *     that transport; in AUTO mode probes go over the system default network.
 *  2. Reports drops and Wi-Fi <-> cellular switches of the default network, and loss /
 *     return of the target network, through [onEvent].
 */
class NetworkWatcher(
    ctx: Context,
    private val mode: ProbeMode,
    private val onEvent: (event: String, detail: String) -> Unit,
) {
    sealed interface Target {
        /** network == null means "use the system default". */
        data class Ready(val network: Network?, val transport: String) : Target
        data object Unavailable : Target
    }

    private val cm = ctx.getSystemService(ConnectivityManager::class.java)

    @Volatile private var targetNetwork: Network? = null
    @Volatile private var defaultNetwork: Network? = null
    @Volatile private var defaultTransport: String = "NONE"
    @Volatile private var started = false

    private val defaultCb = object : ConnectivityManager.NetworkCallback() {
        override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
            val t = transportOf(caps)
            val prev = defaultTransport
            defaultNetwork = network
            if (t != prev) {
                defaultTransport = t
                if (started) {
                    if (prev == "NONE") onEvent("default_up", t)
                    else onEvent("default_switch", "$prev->$t")
                }
            }
        }

        override fun onLost(network: Network) {
            if (network == defaultNetwork) {
                val prev = defaultTransport
                defaultNetwork = null
                defaultTransport = "NONE"
                if (started) onEvent("default_lost", prev)
            }
        }
    }

    private val targetCb = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            val hadNone = targetNetwork == null
            targetNetwork = network
            if (started && hadNone) onEvent("target_up", mode.key)
        }

        override fun onLost(network: Network) {
            if (network == targetNetwork) {
                targetNetwork = null
                if (started) onEvent("target_lost", mode.key)
            }
        }
    }

    fun start() {
        cm.registerDefaultNetworkCallback(defaultCb)
        val transport = when (mode) {
            ProbeMode.WIFI -> NetworkCapabilities.TRANSPORT_WIFI
            ProbeMode.CELLULAR -> NetworkCapabilities.TRANSPORT_CELLULAR
            ProbeMode.AUTO -> null
        }
        if (transport != null) {
            val req = NetworkRequest.Builder()
                .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                .addTransportType(transport)
                .build()
            cm.requestNetwork(req, targetCb)
        }
        // Initial callbacks arrive asynchronously; only report changes after this point.
        started = true
    }

    fun stop() {
        started = false
        runCatching { cm.unregisterNetworkCallback(defaultCb) }
        if (mode != ProbeMode.AUTO) runCatching { cm.unregisterNetworkCallback(targetCb) }
    }

    fun resolve(): Target = when (mode) {
        ProbeMode.AUTO -> {
            val net = cm.activeNetwork
            if (net == null) Target.Unavailable
            else Target.Ready(null, transportOf(cm.getNetworkCapabilities(net)))
        }
        else -> targetNetwork?.let { Target.Ready(it, transportOf(cm.getNetworkCapabilities(it))) }
            ?: Target.Unavailable
    }

    companion object {
        fun transportOf(caps: NetworkCapabilities?): String = when {
            caps == null -> "NONE"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "WIFI"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "CELLULAR"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "ETHERNET"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) -> "VPN"
            else -> "OTHER"
        }
    }
}
