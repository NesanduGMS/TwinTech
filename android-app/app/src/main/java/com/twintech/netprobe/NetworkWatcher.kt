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
    // Function to call when something happens (e.g. "default_lost"). The service gives this.
    private val onEvent: (event: String, detail: String) -> Unit,
) {
    // The answer to "which network should the probe use right now?"
    sealed interface Target {
        /** network == null means "use the system default". */
        data class Ready(val network: Network?, val transport: String) : Target
        // The wanted network is not there (e.g. Wi-Fi mode but Wi-Fi is down).
        data object Unavailable : Target
    }

    // Android's connectivity service: tells us about networks coming and going.
    private val cm = ctx.getSystemService(ConnectivityManager::class.java)

    // @Volatile: these are changed by Android's callbacks and read by the sampling thread.
    @Volatile private var targetNetwork: Network? = null      // the Wi-Fi / mobile network we asked for
    @Volatile private var defaultNetwork: Network? = null     // the network the phone uses normally
    @Volatile private var defaultTransport: String = "NONE"   // WIFI / CELLULAR / NONE
    @Volatile private var started = false

    // Watches the phone's DEFAULT network, to log drops and Wi-Fi <-> mobile switches.
    private val defaultCb = object : ConnectivityManager.NetworkCallback() {
        // Called when the default network changes or its details change.
        override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
            val t = transportOf(caps)
            val prev = defaultTransport
            defaultNetwork = network
            // Only log something if the type really changed (e.g. WIFI -> CELLULAR).
            if (t != prev) {
                defaultTransport = t
                if (started) {
                    if (prev == "NONE") onEvent("default_up", t)
                    else onEvent("default_switch", "$prev->$t")
                }
            }
        }

        // Called when the default network is lost (connection dropped).
        override fun onLost(network: Network) {
            if (network == defaultNetwork) {
                val prev = defaultTransport
                defaultNetwork = null
                defaultTransport = "NONE"
                if (started) onEvent("default_lost", prev)
            }
        }
    }

    // Watches the TARGET network (the one we are testing: Wi-Fi or mobile).
    private val targetCb = object : ConnectivityManager.NetworkCallback() {
        // The target network is now available: remember it so probes can use it.
        override fun onAvailable(network: Network) {
            val hadNone = targetNetwork == null
            targetNetwork = network
            if (started && hadNone) onEvent("target_up", mode.key)
        }

        // The target network went away.
        override fun onLost(network: Network) {
            if (network == targetNetwork) {
                targetNetwork = null
                if (started) onEvent("target_lost", mode.key)
            }
        }
    }

    // Starts watching. Called when a run starts.
    fun start() {
        cm.registerDefaultNetworkCallback(defaultCb)
        // Which type of network do we want? (AUTO = no preference)
        val transport = when (mode) {
            ProbeMode.WIFI -> NetworkCapabilities.TRANSPORT_WIFI
            ProbeMode.CELLULAR -> NetworkCapabilities.TRANSPORT_CELLULAR
            ProbeMode.AUTO -> null
        }
        // Ask Android: "give me a Wi-Fi (or mobile) network with internet".
        // Android then gives us that network through targetCb, even if it is not the default.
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

    // Stops watching. Called when a run stops.
    fun stop() {
        started = false
        runCatching { cm.unregisterNetworkCallback(defaultCb) }
        if (mode != ProbeMode.AUTO) runCatching { cm.unregisterNetworkCallback(targetCb) }
    }

    // Called before every sample: which network should the probe use right now?
    fun resolve(): Target = when (mode) {
        // AUTO: use whatever the phone is using (network = null means "default").
        ProbeMode.AUTO -> {
            val net = cm.activeNetwork
            if (net == null) Target.Unavailable
            else Target.Ready(null, transportOf(cm.getNetworkCapabilities(net)))
        }
        // Wi-Fi only / Mobile only: use the target network, or report "Unavailable" if it is gone.
        else -> targetNetwork?.let { Target.Ready(it, transportOf(cm.getNetworkCapabilities(it))) }
            ?: Target.Unavailable
    }

    companion object {
        // Turns Android's network details into a simple word: WIFI, CELLULAR, etc.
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
