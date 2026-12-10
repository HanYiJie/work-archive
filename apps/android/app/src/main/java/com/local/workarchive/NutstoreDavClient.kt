package com.local.workarchive

import android.util.Base64
import android.util.Xml
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import org.xmlpull.v1.XmlPullParser
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.ConcurrentHashMap

/**
 * 坚果云 WebDAV：列目录不整库同步；GET 仅在打开时按需下载单文件。
 */
object NutstoreDavClient {
    const val DAV_ROOT = "https://dav.jianguoyun.com/dav/"

    data class Creds(
        val user: String,
        val appPassword: String,
        /** 相对 dav 根，如「我的坚果云/工作归档」 */
        val archiveRel: String = "我的坚果云/工作归档",
    )

    data class DavEntry(
        val href: String,
        val name: String,
        val isDir: Boolean,
        val size: Long,
        val mtime: Long,
    )

    private val rfc1123 = SimpleDateFormat("EEE, dd MMM yyyy HH:mm:ss z", Locale.US).apply {
        timeZone = TimeZone.getTimeZone("GMT")
    }

    private val http = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .followRedirects(true)
        .build()

    fun normalizeArchiveRel(raw: String): String =
        raw.trim().trim('/').replace('\\', '/').ifBlank { "工作归档" }

    fun archiveBaseUrl(creds: Creds): String {
        val rel = normalizeArchiveRel(creds.archiveRel)
        return if (rel.isEmpty()) DAV_ROOT
        else DAV_ROOT + encodePath(rel).trimEnd('/') + "/"
    }

    /**
     * 自动探测「工作归档」在 WebDAV 上的真实路径。
     * 本地盘符上的「我的坚果云」不一定等于云端路径。
     */
    fun resolveArchiveRel(creds: Creds): String {
        val preferred = normalizeArchiveRel(creds.archiveRel)
        val candidates = linkedSetOf(
            preferred,
            "工作归档",
            "我的坚果云/工作归档",
            "Nutstore/工作归档",
            "",
        )
        // 先试常见路径
        for (cand in candidates) {
            if (dirExists(creds, cand)) {
                if (looksLikeArchive(creds, cand)) return cand
            }
        }
        // 扫 dav 根：找名叫「工作归档」的夹，或本身就像归档根
        val rootKids = try {
            propfind(creds, DAV_ROOT, depth = "1", notFoundLabel = "坚果云根目录")
        } catch (e: Exception) {
            throw e
        }
        for (item in rootKids) {
            if (!item.isDir) continue
            val name = item.name.ifBlank { hrefFileName(item.href) }
            if (name == "工作归档" && dirExists(creds, name)) return name
            if (name == "我的坚果云" || name == "Nutstore") {
                val nested = "$name/工作归档"
                if (dirExists(creds, nested)) return nested
            }
        }
        // 根目录本身就是归档（含 .archive 或常见项目夹）
        if (looksLikeArchive(creds, "")) return ""

        val tried = candidates.filter { it.isNotEmpty() }.joinToString("、")
        throw IllegalStateException(
            "找不到「工作归档」。已试：$tried。请在坚果云网页确认该文件夹已同步，或把路径改成云端真实目录名。",
        )
    }

    private fun dirExists(creds: Creds, rel: String): Boolean {
        val url = if (rel.isBlank()) DAV_ROOT
        else DAV_ROOT + encodePath(rel.trim('/')) + "/"
        return try {
            propfind(creds, url, depth = "0", notFoundLabel = rel.ifBlank { "/" })
            true
        } catch (e: IllegalStateException) {
            if (e.message?.contains("找不到") == true) false else throw e
        }
    }

    /** 像归档根：有 .archive，或同时有「项目式」子夹。 */
    private fun looksLikeArchive(creds: Creds, rel: String): Boolean {
        val url = if (rel.isBlank()) DAV_ROOT
        else DAV_ROOT + encodePath(rel.trim('/')) + "/"
        val kids = try {
            propfind(creds, url, depth = "1", notFoundLabel = rel.ifBlank { "/" })
        } catch (_: Exception) {
            return false
        }
        var hasArchive = false
        var folderCount = 0
        for (item in kids) {
            if (samePath(item.href, url)) continue
            val name = item.name.ifBlank { hrefFileName(item.href) }
            if (name == ".archive") hasArchive = true
            if (item.isDir && !name.startsWith(".")) folderCount++
        }
        return hasArchive || folderCount > 0
    }

    private val skipNames = setOf(".archive", ".jianguoyun", ".trash", "@eaDir", "__MACOSX", ".DS_Store")

    data class ChildItem(
        val path: String,
        val name: String,
        val isFolder: Boolean,
        val size: Long,
        val mtime: Long,
        val project: String,
        val ext: String = "",
    )

    /** 与电脑端 .archive/meta 下 JSON 一致。 */
    data class MetaRecord(
        val path: String,
        val tags: List<String>,
        val note: String,
        val favorite: Boolean,
    )

    /** 只列某一层（含文件夹），不下整库。prefix 为空＝归档根。 */
    fun listChildren(creds: Creds, prefix: String = ""): List<ChildItem> {
        val base = archiveBaseUrl(creds)
        val rel = sanitizeRelPrefix(prefix, creds.archiveRel)
        val dirUrl = if (rel.isEmpty()) base
        else base.trimEnd('/') + "/" + encodePath(rel) + "/"
        val items = propfind(creds, dirUrl, depth = "1")
        val out = mutableListOf<ChildItem>()
        for (item in items) {
            if (samePath(item.href, dirUrl)) continue
            val name = item.name.ifBlank { hrefFileName(item.href) }
            if (name.isBlank() || name.startsWith(".") || name in skipNames) continue
            val childRel = relativeToArchive(base, item.href) ?: continue
            if (childRel.split('/').any { it.startsWith(".") || it in skipNames }) continue
            val project = childRel.substringBefore('/', missingDelimiterValue = "")
            out += ChildItem(
                path = childRel,
                name = name,
                isFolder = item.isDir,
                size = item.size,
                mtime = item.mtime,
                project = project,
                ext = if (item.isDir) "" else name.substringAfterLast('.', "").lowercase(),
            )
        }
        return out.sortedWith(compareBy<ChildItem> { !it.isFolder }.thenBy { it.name.lowercase() })
    }

    /** 去掉误拼进去的 dav/、归档根前缀，避免路径翻倍。 */
    private fun sanitizeRelPrefix(prefix: String, archiveRel: String): String {
        var r = prefix.trim().trim('/').replace('\\', '/')
        if (r.isEmpty()) return ""
        // 若传入的是完整 URL，只留归档内相对段
        if (r.contains("://") || r.contains("dav.jianguoyun.com")) {
            val abs = if (r.startsWith("http")) r else "https://$r"
            return relativeToArchive(archiveBaseUrl(Creds("", "", archiveRel)), abs) ?: ""
        }
        while (r.startsWith("dav/", ignoreCase = true)) {
            r = r.substring(4)
        }
        val root = normalizeArchiveRel(archiveRel)
        if (root.isNotEmpty()) {
            while (r.equals(root, ignoreCase = true) || r.startsWith("$root/", ignoreCase = true)) {
                r = r.substring(root.length).trimStart('/')
            }
        }
        return r.trim('/')
    }

    /** 递归列出归档下所有文件（搜索用；跳过隐藏目录）。 */
    fun listArchiveFiles(
        creds: Creds,
        meta: Map<String, MetaRecord> = emptyMap(),
    ): List<ApiClient.RemoteEntry> {
        val queue = ArrayDeque<String>()
        queue.add("")
        val out = mutableListOf<ApiClient.RemoteEntry>()
        var requests = 0
        val maxRequests = 800

        while (queue.isNotEmpty()) {
            if (requests >= maxRequests) break
            val prefix = queue.removeFirst()
            val children = listChildren(creds, prefix)
            requests++
            for (c in children) {
                if (c.isFolder) {
                    queue.add(c.path)
                    continue
                }
                val m = meta[c.path]
                out += ApiClient.RemoteEntry(
                    path = c.path,
                    name = c.name,
                    project = c.project,
                    tags = m?.tags.orEmpty(),
                    note = m?.note.orEmpty(),
                    favorite = m?.favorite == true,
                    mtime = c.mtime,
                    size = c.size,
                    ext = c.ext,
                )
            }
        }
        return out.sortedBy { it.path.lowercase() }
    }

    /** 拉取云端 .archive/meta 全部 JSON（标签/备注/收藏），按 path 建索引。 */
    fun loadMetaIndex(creds: Creds): Map<String, MetaRecord> {
        val base = archiveBaseUrl(creds)
        val metaUrl = base.trimEnd('/') + "/" + encodePath(".archive/meta") + "/"
        val items = try {
            propfind(creds, metaUrl, depth = "1")
        } catch (_: Exception) {
            return emptyMap()
        }
        val jsonHrefs = items.mapNotNull { item ->
            if (samePath(item.href, metaUrl)) return@mapNotNull null
            if (item.isDir) return@mapNotNull null
            val name = item.name.ifBlank { hrefFileName(item.href) }
            if (!name.endsWith(".json", ignoreCase = true)) return@mapNotNull null
            item.href
        }
        if (jsonHrefs.isEmpty()) return emptyMap()

        val out = ConcurrentHashMap<String, MetaRecord>()
        val pool = Executors.newFixedThreadPool(12.coerceAtMost(jsonHrefs.size.coerceAtLeast(1)))
        try {
            val futures = jsonHrefs.map { href ->
                pool.submit {
                    runCatching {
                        val text = getText(creds, href)
                        val rec = parseMetaJson(text) ?: return@runCatching
                        if (rec.path.isNotBlank()) out[rec.path] = rec
                    }
                }
            }
            futures.forEach { runCatching { it.get(45, TimeUnit.SECONDS) } }
        } finally {
            pool.shutdownNow()
        }
        return out
    }

    private fun getText(creds: Creds, url: String): String {
        val req = Request.Builder()
            .url(url)
            .header("Authorization", basicAuth(creds))
            .get()
            .build()
        http.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) return ""
            return resp.body?.string().orEmpty()
        }
    }

    private fun parseMetaJson(text: String): MetaRecord? {
        if (text.isBlank()) return null
        return try {
            val obj = JSONObject(text)
            val path = obj.optString("path").replace('\\', '/').trim().trim('/')
            val tags = mutableListOf<String>()
            val arr = obj.optJSONArray("tags")
            if (arr != null) {
                for (i in 0 until arr.length()) {
                    val t = arr.optString(i).trim()
                    if (t.isNotEmpty()) tags += t
                }
            }
            MetaRecord(
                path = path,
                tags = tags,
                note = obj.optString("note"),
                favorite = obj.optBoolean("favorite"),
            )
        } catch (_: Exception) {
            null
        }
    }

    fun downloadToFile(creds: Creds, relPath: String, dest: File): File {
        val base = archiveBaseUrl(creds)
        val clean = sanitizeRelPrefix(relPath, creds.archiveRel)
        val url = base.trimEnd('/') + "/" + encodePath(clean.trimStart('/'))
        val req = Request.Builder()
            .url(url)
            .header("Authorization", basicAuth(creds))
            .get()
            .build()
        http.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw IllegalStateException("下载失败 ${resp.code} ${resp.body?.string()?.take(120).orEmpty()}")
            }
            dest.parentFile?.mkdirs()
            resp.body?.byteStream()?.use { input ->
                FileOutputStream(dest).use { output -> input.copyTo(output) }
            } ?: throw IllegalStateException("下载内容为空")
            return dest
        }
    }

    /** 探测归档目录是否存在；失败抛异常。 */
    fun ping(creds: Creds) {
        propfind(
            creds,
            archiveBaseUrl(creds),
            depth = "0",
            notFoundLabel = normalizeArchiveRel(creds.archiveRel).ifBlank { "（坚果云根）" },
        )
    }

    private fun propfind(
        creds: Creds,
        url: String,
        depth: String,
        notFoundLabel: String? = null,
    ): List<DavEntry> {
        val xml = """
            <?xml version="1.0" encoding="utf-8"?>
            <d:propfind xmlns:d="DAV:">
              <d:prop>
                <d:displayname/>
                <d:getcontentlength/>
                <d:getlastmodified/>
                <d:resourcetype/>
              </d:prop>
            </d:propfind>
        """.trimIndent()
        val body = xml.toRequestBody("application/xml; charset=utf-8".toMediaType())
        val req = Request.Builder()
            .url(url)
            .header("Authorization", basicAuth(creds))
            .header("Depth", depth)
            .method("PROPFIND", body)
            .build()
        http.newCall(req).execute().use { resp ->
            val text = resp.body?.string().orEmpty()
            when (resp.code) {
                401, 403 -> throw IllegalStateException(
                    "账号或应用密码不对（${resp.code}）。请在坚果云网页「安全选项」生成应用密码。",
                )
                404 -> throw IllegalStateException(
                    "找不到目录：${notFoundLabel ?: url}。请确认云端路径。",
                )
            }
            if (resp.code !in 200..299 && resp.code != 207) {
                throw IllegalStateException("坚果云错误 ${resp.code} ${text.take(160)}")
            }
            return parseMultistatus(text, collectionUrl = url)
        }
    }

    private fun basicAuth(creds: Creds): String {
        val token = Base64.encodeToString(
            "${creds.user.trim()}:${creds.appPassword.trim()}".toByteArray(Charsets.UTF_8),
            Base64.NO_WRAP,
        )
        return "Basic $token"
    }

    private fun parseMultistatus(xml: String, collectionUrl: String): List<DavEntry> {
        val parser = Xml.newPullParser()
        parser.setFeature(XmlPullParser.FEATURE_PROCESS_NAMESPACES, false)
        parser.setInput(xml.reader())
        val out = mutableListOf<DavEntry>()
        var event = parser.eventType
        var href = ""
        var displayName = ""
        var length = 0L
        var mtime = 0L
        var isDir = false
        var inResourcetype = false

        fun localName(raw: String?): String =
            raw.orEmpty().substringAfterLast(':').lowercase()

        fun flush() {
            if (href.isNotEmpty()) {
                val abs = absolutizeHref(href, collectionUrl)
                out += DavEntry(
                    href = abs,
                    name = displayName.ifBlank { hrefFileName(abs) },
                    isDir = isDir || href.endsWith("/") || abs.endsWith("/"),
                    size = length,
                    mtime = mtime,
                )
            }
            href = ""
            displayName = ""
            length = 0L
            mtime = 0L
            isDir = false
        }

        while (event != XmlPullParser.END_DOCUMENT) {
            when (event) {
                XmlPullParser.START_TAG -> {
                    when (localName(parser.name)) {
                        "response" -> {
                            href = ""
                            displayName = ""
                            length = 0L
                            mtime = 0L
                            isDir = false
                        }
                        "href" -> href = parser.nextText().trim()
                        "displayname" ->
                            displayName = runCatching { parser.nextText().trim() }.getOrDefault("")
                        "getcontentlength" ->
                            length = runCatching { parser.nextText().trim().toLong() }.getOrDefault(0L)
                        "getlastmodified" -> {
                            val raw = runCatching { parser.nextText().trim() }.getOrDefault("")
                            mtime = parseHttpDate(raw)
                        }
                        "resourcetype" -> inResourcetype = true
                        "collection" -> if (inResourcetype) isDir = true
                    }
                }
                XmlPullParser.END_TAG -> {
                    when (localName(parser.name)) {
                        "resourcetype" -> inResourcetype = false
                        "response" -> flush()
                    }
                }
            }
            event = parser.next()
        }
        return out
    }

    private fun parseHttpDate(raw: String): Long {
        if (raw.isBlank()) return 0L
        return runCatching { rfc1123.parse(raw)?.time ?: 0L }.getOrDefault(0L)
    }

    private fun encodePath(path: String): String =
        path.split('/').filter { it.isNotEmpty() }.joinToString("/") { seg ->
            java.net.URLEncoder.encode(seg, Charsets.UTF_8.name()).replace("+", "%20")
        }

    private fun hrefFileName(href: String): String {
        val clean = href.trimEnd('/')
        val last = clean.substringAfterLast('/')
        return java.net.URLDecoder.decode(last, Charsets.UTF_8.name())
    }

    /**
     * 相对 href 必须相对「当前集合 URL」解析，不能一律拼到 /dav/，
     * 否则会变成 /dav/…/dav/… 路径翻倍。
     */
    private fun absolutizeHref(href: String, collectionUrl: String): String {
        val h = href.trim()
        if (h.startsWith("http://") || h.startsWith("https://")) return h
        if (h.startsWith("/")) return "https://dav.jianguoyun.com$h"
        val base = ensureTrailingSlash(collectionUrl)
        return base + h.trimStart('/')
    }

    private fun ensureTrailingSlash(url: String): String =
        if (url.endsWith("/")) url else "$url/"

    private fun samePath(a: String, b: String): Boolean {
        fun norm(s: String) = decodePathSegments(pathOnly(s)).trimEnd('/').lowercase()
        return norm(a) == norm(b)
    }

    private fun decodePathSegments(path: String): String =
        path.split('/').joinToString("/") { seg ->
            if (seg.isEmpty()) ""
            else runCatching {
                java.net.URLDecoder.decode(seg.replace("+", "%2B"), Charsets.UTF_8.name())
            }.getOrDefault(seg)
        }

    private fun relativeToArchive(archiveBase: String, fileHref: String): String? {
        val basePath = decodePathSegments(pathOnly(archiveBase)).trimEnd('/')
        val filePath = decodePathSegments(pathOnly(fileHref)).trimEnd('/')
        if (basePath.isEmpty()) return null
        if (!filePath.startsWith(basePath, ignoreCase = true)) return null
        var rel = filePath.substring(basePath.length).trimStart('/')
        if (rel.isEmpty()) return null
        // 再清一次误带的归档前缀 / dav/
        val root = decodePathSegments(pathOnly(archiveBase))
            .trim('/')
            .removePrefix("dav/")
            .trim('/')
        while (rel.startsWith("dav/", ignoreCase = true)) {
            rel = rel.substring(4)
        }
        if (root.isNotEmpty()) {
            while (rel.equals(root, ignoreCase = true) || rel.startsWith("$root/", ignoreCase = true)) {
                rel = rel.substring(root.length).trimStart('/')
            }
        }
        if (rel.isEmpty()) return null
        return rel
    }

    private fun pathOnly(url: String): String {
        val noScheme = url.substringAfter("://", url)
        return "/" + noScheme.substringAfter('/', missingDelimiterValue = noScheme)
    }
}
