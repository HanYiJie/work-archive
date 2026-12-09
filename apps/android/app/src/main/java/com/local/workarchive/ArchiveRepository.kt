package com.local.workarchive

/**
 * 旧版：直接读本机坚果云目录并写回 meta。
 * 现已改为局域网只读下载（ApiClient），本文件保留空壳避免误引用。
 */
@Deprecated("Use ApiClient — phone is download-only over LAN")
object ArchiveRepository
