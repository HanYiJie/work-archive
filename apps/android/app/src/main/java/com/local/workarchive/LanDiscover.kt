package com.local.workarchive

import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.NetworkInterface
import java.net.URL
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
object LanDiscover {
    /** 本机局域网 IPv4（优先非链路本地）。 */
    fun localIpv4(): String? {
        val found = mutableListOf<String>()
        val ifaces = NetworkInterface.getNetworkInterfaces() ?: return null
        for (iface in ifaces) {
            if (!iface.isUp || iface.isLoopback) continue
            for (addr in iface.inetAddresses) {
                if (addr is Inet4Address && !addr.isLoopbackAddress) {
                    val ip = addr.hostAddress ?: continue
                    if (ip.startsWith("169.254.")) continue
                    found += ip
                }
            }
        }
        return found.firstOrNull { it.startsWith("192.168.") }
            ?: found.firstOrNull { it.startsWith("10.") }
            ?: found.firstOrNull()
    }

    /**
     * 扫描同网段常见主机的 :8766，返回可用 base URL 列表（快失败）。
     */
    fun scanArchiveServers(port: Int = 8766, timeoutMs: Int = 250): List<String> {
        val me = localIpv4() ?: return emptyList()
        val prefix = me.substringBeforeLast('.')
        val selfLast = me.substringAfterLast('.').toIntOrNull()
        val hits = java.util.Collections.synchronizedList(mutableListOf<String>())
        val pool = Executors.newFixedThreadPool(32)
        try {
            // 优先扫本机常见网关/自己附近，再扫全段
            val order = LinkedHashSet<Int>()
            listOf(1, 2, 100, 101, 102, 200, selfLast ?: -1).forEach { if (it in 1..254) order += it }
            for (i in 1..254) order += i
            val tasks = order.map { last ->
                pool.submit {
                    val host = "$prefix.$last"
                    if (host == me) return@submit
                    val base = "http://$host:$port"
                    if (probe(base, timeoutMs)) hits += base
                }
            }
            tasks.forEach { runCatching { it.get(4, TimeUnit.SECONDS) } }
        } finally {
            pool.shutdownNow()
        }
        return hits.distinct()
    }

    fun probe(baseUrl: String, timeoutMs: Int = 600): Boolean {
        val base = ApiClient.normalizeBase(baseUrl)
        return try {
            val conn = (URL("$base/api/config").openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                requestMethod = "GET"
            }
            try {
                val code = conn.responseCode
                if (code !in 200..299) return false
                val text = conn.inputStream.bufferedReader().readText()
                text.contains("phone_urls") || text.contains("archive_root") || text.contains("\"ok\"")
            } finally {
                conn.disconnect()
            }
        } catch (_: Exception) {
            false
        }
    }

    /** 单次探测：先试历史/输入，再扫网段，返回第一个可用。 */
    fun findFirst(candidates: List<String>, port: Int = 8766): String? {
        for (c in candidates) {
            val n = ApiClient.normalizeBase(c)
            if (probe(n, 800)) return n
        }
        return scanArchiveServers(port).firstOrNull()
    }
}
