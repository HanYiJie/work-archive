package com.local.workarchive

import android.content.Context
import android.net.Uri
import androidx.documentfile.provider.DocumentFile
import org.json.JSONObject
import java.security.MessageDigest

object ArchiveRepository {
    private fun sha1(text: String): String {
        val dig = MessageDigest.getInstance("SHA-1").digest(text.toByteArray(Charsets.UTF_8))
        return dig.joinToString("") { "%02x".format(it) }
    }

    fun metaKey(relPath: String): String = sha1(relPath.replace('\\', '/').trimStart('/'))

    fun scan(context: Context, treeUri: Uri): List<ArchiveEntry> {
        val root = DocumentFile.fromTreeUri(context, treeUri) ?: return emptyList()
        val metaMap = loadAllMeta(context, root)
        val out = mutableListOf<ArchiveEntry>()
        walk(root, "") { file, rel ->
            if (!file.isFile) return@walk
            if (rel.startsWith(".archive/")) return@walk
            val meta = metaMap[rel] ?: EntryMeta(path = rel)
            val project = rel.substringBefore('/', missingDelimiterValue = rel)
            out += ArchiveEntry(
                path = rel,
                name = file.name ?: rel.substringAfterLast('/'),
                project = project,
                uri = file.uri,
                mime = file.type,
                tags = meta.tags,
                note = meta.note,
                favorite = meta.favorite,
                mtime = file.lastModified(),
            )
        }
        return out.sortedByDescending { it.mtime }
    }

    fun saveMeta(context: Context, treeUri: Uri, meta: EntryMeta) {
        val root = DocumentFile.fromTreeUri(context, treeUri) ?: return
        val archive = root.findFile(".archive") ?: root.createDirectory(".archive") ?: return
        val metaDir = archive.findFile("meta") ?: archive.createDirectory("meta") ?: return
        val name = metaKey(meta.path) + ".json"
        val existing = metaDir.findFile(name)
        val target = existing ?: metaDir.createFile("application/json", name) ?: return
        val obj = JSONObject()
            .put("path", meta.path.replace('\\', '/'))
            .put("tags", org.json.JSONArray(meta.tags))
            .put("note", meta.note)
            .put("favorite", meta.favorite)
            .put("updated_at", java.time.OffsetDateTime.now().toString())
        context.contentResolver.openOutputStream(target.uri, "wt")?.use { out ->
            out.write(obj.toString(2).toByteArray(Charsets.UTF_8))
        }
    }

    private fun loadAllMeta(context: Context, root: DocumentFile): Map<String, EntryMeta> {
        val archive = root.findFile(".archive") ?: return emptyMap()
        val metaDir = archive.findFile("meta") ?: return emptyMap()
        val map = mutableMapOf<String, EntryMeta>()
        metaDir.listFiles().forEach { f ->
            if (!f.isFile || f.name?.endsWith(".json") != true) return@forEach
            try {
                context.contentResolver.openInputStream(f.uri)?.use { input ->
                    val text = input.bufferedReader(Charsets.UTF_8).readText()
                    val obj = JSONObject(text)
                    val path = obj.optString("path").replace('\\', '/')
                    if (path.isBlank()) return@use
                    val tags = mutableListOf<String>()
                    val arr = obj.optJSONArray("tags")
                    if (arr != null) {
                        for (i in 0 until arr.length()) {
                            val t = arr.optString(i).trim()
                            if (t.isNotEmpty()) tags += t
                        }
                    }
                    map[path] = EntryMeta(
                        path = path,
                        tags = tags,
                        note = obj.optString("note"),
                        favorite = obj.optBoolean("favorite"),
                    )
                }
            } catch (_: Exception) {
            }
        }
        return map
    }

    private fun walk(dir: DocumentFile, prefix: String, onFile: (DocumentFile, String) -> Unit) {
        dir.listFiles().forEach { child ->
            val name = child.name ?: return@forEach
            if (name.startsWith(".") && name != ".archive") {
                // still enter .archive for meta loading separately; skip other dot dirs
                if (prefix.isEmpty() && name == ".archive") {
                    // skip walking into archive during file collect; handled elsewhere
                    return@forEach
                }
                if (name != ".archive") return@forEach
            }
            val rel = if (prefix.isEmpty()) name else "$prefix/$name"
            if (child.isDirectory) {
                if (name == ".archive" || name == ".jianguoyun" || name == ".trash") return@forEach
                walk(child, rel, onFile)
            } else {
                onFile(child, rel)
            }
        }
    }
}
