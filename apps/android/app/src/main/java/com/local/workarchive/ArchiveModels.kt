package com.local.workarchive

data class EntryMeta(
    val path: String,
    val tags: List<String> = emptyList(),
    val note: String = "",
    val favorite: Boolean = false,
)

data class ArchiveEntry(
    val path: String,
    val name: String,
    val project: String,
    val uri: android.net.Uri,
    val mime: String?,
    val tags: List<String>,
    val note: String,
    val favorite: Boolean,
    val mtime: Long = 0L,
)
