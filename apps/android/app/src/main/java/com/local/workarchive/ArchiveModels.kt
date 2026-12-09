package com.local.workarchive

data class ArchiveEntry(
    val path: String,
    val name: String,
    val project: String,
    val tags: List<String>,
    val note: String,
    val favorite: Boolean,
    val mtime: Long = 0L,
    val size: Long = 0L,
    val ext: String = "",
    val isFolder: Boolean = false,
)
