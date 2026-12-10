package com.local.workarchive

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 坚果云标签索引本地缓存，避免每次刷新都全量下载 .archive/meta。
 */
object CloudMetaCache {
    private const val FILE_NAME = "cloud_meta_cache.json"
    /** 超过此时间视为过期，连接时后台更新；仍可先用缓存秒开。 */
    const val STALE_MS = 6L * 60 * 60 * 1000

    data class Snapshot(
        val user: String,
        val archiveRel: String,
        val at: Long,
        val items: Map<String, NutstoreDavClient.MetaRecord>,
    )

    private fun file(ctx: Context): File = File(ctx.filesDir, FILE_NAME)

    fun load(ctx: Context, user: String, archiveRel: String): Snapshot? {
        val f = file(ctx)
        if (!f.exists()) return null
        return try {
            val obj = JSONObject(f.readText(Charsets.UTF_8))
            val u = obj.optString("user")
            val root = obj.optString("archiveRel")
            if (u != user || root != archiveRel) return null
            val at = obj.optLong("at", 0L)
            val itemsObj = obj.optJSONObject("items") ?: return null
            val map = LinkedHashMap<String, NutstoreDavClient.MetaRecord>()
            val keys = itemsObj.keys()
            while (keys.hasNext()) {
                val path = keys.next()
                val rec = itemsObj.optJSONObject(path) ?: continue
                val tags = mutableListOf<String>()
                val arr = rec.optJSONArray("tags")
                if (arr != null) {
                    for (i in 0 until arr.length()) {
                        val t = arr.optString(i).trim()
                        if (t.isNotEmpty()) tags += t
                    }
                }
                map[path] = NutstoreDavClient.MetaRecord(
                    path = path,
                    tags = tags,
                    note = rec.optString("note"),
                    favorite = rec.optBoolean("favorite"),
                )
            }
            Snapshot(user = u, archiveRel = root, at = at, items = map)
        } catch (_: Exception) {
            null
        }
    }

    fun save(
        ctx: Context,
        user: String,
        archiveRel: String,
        items: Map<String, NutstoreDavClient.MetaRecord>,
    ) {
        try {
            val itemsObj = JSONObject()
            for ((path, rec) in items) {
                if (path.isBlank()) continue
                val tags = JSONArray()
                rec.tags.forEach { tags.put(it) }
                itemsObj.put(
                    path,
                    JSONObject()
                        .put("tags", tags)
                        .put("note", rec.note)
                        .put("favorite", rec.favorite),
                )
            }
            val root = JSONObject()
                .put("user", user)
                .put("archiveRel", archiveRel)
                .put("at", System.currentTimeMillis())
                .put("items", itemsObj)
            file(ctx).writeText(root.toString(), Charsets.UTF_8)
        } catch (_: Exception) {
            // 缓存失败不影响主流程
        }
    }

    fun isFresh(at: Long, now: Long = System.currentTimeMillis()): Boolean =
        at > 0L && now - at < STALE_MS
}
