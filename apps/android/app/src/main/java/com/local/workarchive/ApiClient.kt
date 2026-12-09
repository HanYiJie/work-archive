package com.local.workarchive

import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

object ApiClient {
    data class Index(
        val entries: List<RemoteEntry>,
        val projects: List<String>,
        val folders: List<String>,
    )

    data class RemoteEntry(
        val path: String,
        val name: String,
        val project: String,
        val tags: List<String>,
        val note: String,
        val favorite: Boolean,
        val mtime: Long,
        val size: Long,
        val ext: String,
    )

    /** 支持完整 URL，或只填 `192.168.x.x` / `192.168.x.x:8766`。 */
    fun normalizeBase(url: String): String {
        var s = url.trim().trimEnd('/')
        if (s.isEmpty()) return "http://192.168.3.45:8766"
        if (!s.contains("://")) {
            s = if (s.matches(Regex("^\\d{1,3}(\\.\\d{1,3}){3}(:\\d+)?$"))) {
                val hostPort = if (s.contains(":")) s else "$s:8766"
                "http://$hostPort"
            } else {
                "http://$s"
            }
        }
        // http://host 无端口时补 8766
        val after = s.substringAfter("://")
        if (!after.contains(":") && after.matches(Regex("^\\d{1,3}(\\.\\d{1,3}){3}$"))) {
            s = "$s:8766"
        }
        return s.trimEnd('/')
    }

    fun fetchIndex(baseUrl: String): Index {
        val base = normalizeBase(baseUrl)
        val conn = (URL("$base/api/entries?force=0").openConnection() as HttpURLConnection).apply {
            connectTimeout = 8000
            readTimeout = 20000
            requestMethod = "GET"
        }
        try {
            val code = conn.responseCode
            val text = (if (code in 200..299) conn.inputStream else conn.errorStream)
                ?.bufferedReader(Charsets.UTF_8)?.readText().orEmpty()
            if (code !in 200..299) {
                val err = runCatching { JSONObject(text).optString("error") }.getOrNull()
                throw IllegalStateException(err?.ifBlank { null } ?: "服务器错误 $code")
            }
            val obj = JSONObject(text)
            val entries = mutableListOf<RemoteEntry>()
            val arr = obj.optJSONArray("entries")
            if (arr != null) {
                for (i in 0 until arr.length()) {
                    val e = arr.getJSONObject(i)
                    val tags = mutableListOf<String>()
                    val tarr = e.optJSONArray("tags")
                    if (tarr != null) {
                        for (j in 0 until tarr.length()) {
                            val t = tarr.optString(j).trim()
                            if (t.isNotEmpty()) tags += t
                        }
                    }
                    val mtimeSec = e.optDouble("mtime", 0.0)
                    val mtimeMs = if (mtimeSec > 1_000_000_000_000) mtimeSec.toLong()
                    else (mtimeSec * 1000).toLong()
                    entries += RemoteEntry(
                        path = e.optString("path").replace('\\', '/'),
                        name = e.optString("name"),
                        project = e.optString("project"),
                        tags = tags,
                        note = e.optString("note"),
                        favorite = e.optBoolean("favorite"),
                        mtime = mtimeMs,
                        size = e.optLong("size"),
                        ext = e.optString("ext"),
                    )
                }
            }
            val projects = mutableListOf<String>()
            val parr = obj.optJSONArray("projects")
            if (parr != null) {
                for (i in 0 until parr.length()) {
                    val p = parr.optString(i).trim()
                    if (p.isNotEmpty() && p != "未分类") projects += p
                }
            }
            val folders = mutableListOf<String>()
            val farr = obj.optJSONArray("folders")
            if (farr != null) {
                for (i in 0 until farr.length()) {
                    val f = farr.optString(i).trim()
                    if (f.isNotEmpty()) folders += f
                }
            }
            return Index(entries = entries, projects = projects, folders = folders)
        } finally {
            conn.disconnect()
        }
    }

    fun downloadToFile(baseUrl: String, relPath: String, dest: File): File {
        val base = normalizeBase(baseUrl)
        val q = URLEncoder.encode(relPath, Charsets.UTF_8.name())
        val conn = (URL("$base/api/download?path=$q").openConnection() as HttpURLConnection).apply {
            connectTimeout = 10000
            readTimeout = 120000
            requestMethod = "GET"
        }
        try {
            val code = conn.responseCode
            if (code !in 200..299) {
                val err = conn.errorStream?.bufferedReader()?.readText().orEmpty()
                throw IllegalStateException("下载失败 $code $err")
            }
            dest.parentFile?.mkdirs()
            conn.inputStream.use { input ->
                FileOutputStream(dest).use { output -> input.copyTo(output) }
            }
            return dest
        } finally {
            conn.disconnect()
        }
    }
}
