package com.local.workarchive

import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.TextWatcher
import android.view.View
import android.webkit.MimeTypeMap
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.FileProvider
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.LinearLayoutManager
import com.local.workarchive.databinding.ActivityMainBinding
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

class MainActivity : AppCompatActivity() {
    private lateinit var binding: ActivityMainBinding
    private lateinit var adapter: EntryAdapter
    private lateinit var spineAdapter: SpineAdapter

    /** 当前文件夹内显示的条目（含文件夹） */
    private var folderEntries: List<ArchiveEntry> = emptyList()
    private var searchBlobs: List<String> = emptyList()

    /** 局域网：完整文件索引，用于搜素 / 拼文件夹 */
    private var lanFiles: List<ArchiveEntry> = emptyList()
    private var cloudSearchFiles: List<ArchiveEntry> = emptyList()
    /** 坚果云：电脑端写入的标签/备注/收藏 */
    private var cloudMeta: Map<String, NutstoreDavClient.MetaRecord> = emptyMap()

    private var folderPrefix: String = ""
    private var rootProjects: List<String> = emptyList()
    private var activeProject: String = ""
    private var activeFilter: String = "all"
    private var setupExpanded: Boolean = true
    private var connected: Boolean = false

    private val filterHandler = Handler(Looper.getMainLooper())
    private var filterRunnable: Runnable? = null

    /** cloud | lan */
    private var connectMode: String = "cloud"

    private val prefs by lazy { getSharedPreferences("work_archive", MODE_PRIVATE) }

    private fun serverUrl(): String =
        ApiClient.normalizeBase(
            binding.edtServer.text?.toString()
                ?: prefs.getString("server_url", null)
                ?: "",
        )

    private fun nutstoreCreds(): NutstoreDavClient.Creds =
        NutstoreDavClient.Creds(
            user = binding.edtUser.text?.toString()?.trim().orEmpty()
                .ifBlank { prefs.getString("nutstore_user", "") ?: "" },
            appPassword = binding.edtPass.text?.toString()?.trim().orEmpty()
                .ifBlank { prefs.getString("nutstore_pass", "") ?: "" },
            archiveRel = binding.edtRoot.text?.toString()?.trim().orEmpty()
                .ifBlank { prefs.getString("nutstore_root", "工作归档") ?: "工作归档" },
        )

    private fun localFavs(): MutableSet<String> =
        prefs.getStringSet("local_favs", emptySet())?.toMutableSet() ?: mutableSetOf()

    private fun saveLocalFavs(set: Set<String>) {
        prefs.edit().putStringSet("local_favs", set).apply()
    }

    private fun lanHistory(): MutableList<String> {
        val raw = prefs.getString("lan_history", "") ?: ""
        return raw.split("|").map { it.trim() }.filter { it.isNotEmpty() }.toMutableList()
    }

    private fun pushLanHistory(url: String) {
        val n = ApiClient.normalizeBase(url)
        val list = lanHistory()
        list.remove(n)
        list.add(0, n)
        prefs.edit().putString("lan_history", list.take(6).joinToString("|")).apply()
        renderLanHistory()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        connectMode = prefs.getString("connect_mode", "cloud") ?: "cloud"
        binding.edtServer.setText(
            prefs.getString("server_url", "")?.removePrefix("http://")?.removePrefix("https://")
                ?: "",
        )
        binding.edtUser.setText(prefs.getString("nutstore_user", ""))
        binding.edtPass.setText(prefs.getString("nutstore_pass", ""))
        binding.edtRoot.setText(prefs.getString("nutstore_root", "工作归档"))

        adapter = EntryAdapter(
            onClick = { entry -> onEntryClick(entry) },
            onLongClick = { entry -> showEntryActions(entry) },
        )
        binding.recycler.layoutManager = LinearLayoutManager(this)
        binding.recycler.adapter = adapter

        spineAdapter = SpineAdapter { key ->
            activeProject = key
            folderPrefix = key
            binding.txtTitle.text =
                if (key.isEmpty()) "工作归档 · 全部" else "工作归档 · $key"
            spineAdapter.submit(rootProjects, activeProject)
            loadFolder()
        }
        binding.spineList.layoutManager =
            LinearLayoutManager(this, LinearLayoutManager.HORIZONTAL, false)
        binding.spineList.adapter = spineAdapter

        binding.modeCloud.setOnClickListener { setMode("cloud") }
        binding.modeLan.setOnClickListener { setMode("lan") }
        binding.btnConnect.setOnClickListener { connectAndRefresh() }
        binding.btnScanLan.setOnClickListener { scanLan() }
        binding.btnQuickRefresh.setOnClickListener { loadFolder(forceRemote = true) }
        binding.btnQuickRefresh.setOnLongClickListener {
            if (connectMode == "cloud" && connected) {
                reloadCloudMeta(showToast = true)
                true
            } else {
                false
            }
        }
        binding.btnToggleSetup.setOnClickListener { toggleSetup() }
        binding.btnUp.setOnClickListener { goUp() }
        binding.rowConnected.setOnClickListener { /* 保留点击空白不展开 */ }
        bindChips()
        setMode(connectMode, persist = false)
        renderLanHistory()

        binding.edtSearch.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) { scheduleFilter() }
        })

        val hasCloud = !prefs.getString("nutstore_user", null).isNullOrBlank() &&
            !prefs.getString("nutstore_pass", null).isNullOrBlank()
        val hasLan = !prefs.getString("server_url", null).isNullOrBlank()
        if (connectMode == "cloud" && hasCloud) {
            setupExpanded = false
            connectAndRefresh()
        } else if (connectMode == "lan" && hasLan) {
            setupExpanded = false
            connectAndRefresh()
        } else {
            applySetupVisibility()
        }
    }

    private fun toggleSetup() {
        setupExpanded = !setupExpanded
        applySetupVisibility()
    }

    private fun applySetupVisibility() {
        val showForm = setupExpanded || !connected
        binding.panelSetup.visibility = if (showForm) View.VISIBLE else View.GONE
        binding.rowConnected.visibility = if (connected && !showForm) View.VISIBLE else View.GONE
        binding.btnToggleSetup.visibility = if (connected) View.VISIBLE else View.GONE
        binding.btnToggleSetup.text = if (showForm) "收起" else "设置"
        binding.rowBreadcrumb.visibility = if (connected) View.VISIBLE else View.GONE
    }

    private fun markConnected(summary: String) {
        connected = true
        setupExpanded = false
        binding.txtConnected.text = summary
        binding.txtSubtitle.text = summary
        applySetupVisibility()
    }

    private fun setMode(mode: String, persist: Boolean = true) {
        connectMode = mode
        if (persist) prefs.edit().putString("connect_mode", mode).apply()
        val cloud = mode == "cloud"
        binding.panelCloud.visibility = if (cloud) View.VISIBLE else View.GONE
        binding.panelLan.visibility = if (cloud) View.GONE else View.VISIBLE
        binding.btnScanLan.visibility = if (cloud) View.GONE else View.VISIBLE
        styleModeChip(binding.modeCloud, cloud)
        styleModeChip(binding.modeLan, !cloud)
        binding.btnConnect.text =
            if (cloud) getString(R.string.btn_connect_cloud) else getString(R.string.btn_connect_lan)
        if (!connected) {
            binding.txtSubtitle.text = if (cloud) {
                "登录坚果云 · 看文件夹 · 点开才下文件"
            } else {
                "同 WiFi · 可只填 IP 或点「扫描同 WiFi」"
            }
            binding.txtStatus.text = if (cloud) {
                "填账号 + 应用密码后登录。连上后表单会自动收起。"
            } else {
                "填电脑 IP（如 192.168.3.45）或扫描。连上后表单会收起。"
            }
        }
        binding.txtHint.text =
            if (cloud) getString(R.string.hint_long_press_cloud)
            else getString(R.string.hint_long_press_lan)
    }

    private fun renderLanHistory() {
        val row = binding.lanHistoryRow
        row.removeAllViews()
        for (url in lanHistory()) {
            val short = url.removePrefix("http://").removePrefix("https://")
            val chip = TextView(this).apply {
                text = short
                setBackgroundResource(R.drawable.bg_mode_off)
                setTextColor(0xFFFFFFFF.toInt())
                textSize = 12f
                setPadding(24, 14, 24, 14)
                setOnClickListener {
                    binding.edtServer.setText(short)
                    connectAndRefresh()
                }
            }
            val lp = android.widget.LinearLayout.LayoutParams(
                android.widget.LinearLayout.LayoutParams.WRAP_CONTENT,
                android.widget.LinearLayout.LayoutParams.WRAP_CONTENT,
            )
            lp.marginEnd = 16
            row.addView(chip, lp)
        }
    }

    private fun connectAndRefresh() {
        if (connectMode == "cloud") {
            val c = nutstoreCreds()
            if (c.user.isBlank() || c.appPassword.isBlank()) {
                Toast.makeText(this, "请填写坚果云账号和应用密码", Toast.LENGTH_SHORT).show()
                return
            }
            prefs.edit()
                .putString("nutstore_user", c.user)
                .putString("nutstore_pass", c.appPassword)
                .putString("nutstore_root", NutstoreDavClient.normalizeArchiveRel(c.archiveRel))
                .putString("connect_mode", "cloud")
                .apply()
            binding.edtRoot.setText(NutstoreDavClient.normalizeArchiveRel(c.archiveRel))
            folderPrefix = ""
            activeProject = ""
            cloudSearchFiles = emptyList()
            refreshCloudRoot()
        } else {
            val raw = binding.edtServer.text?.toString()?.trim().orEmpty()
                .ifBlank { prefs.getString("server_url", "") ?: "" }
            if (raw.isBlank()) {
                Toast.makeText(this, "请填电脑 IP，或点「扫描同 WiFi」", Toast.LENGTH_SHORT).show()
                return
            }
            val url = ApiClient.normalizeBase(raw)
            prefs.edit()
                .putString("server_url", url)
                .putString("connect_mode", "lan")
                .apply()
            binding.edtServer.setText(url.removePrefix("http://").removePrefix("https://"))
            folderPrefix = ""
            activeProject = ""
            refreshLanIndex(url)
        }
    }

    private fun scanLan() {
        binding.txtStatus.text = "正在扫描同 WiFi 的电脑服务…"
        lifecycleScope.launch {
            try {
                val history = lanHistory()
                val typed = binding.edtServer.text?.toString()?.trim().orEmpty()
                val found = withContext(Dispatchers.IO) {
                    val cands = mutableListOf<String>()
                    if (typed.isNotBlank()) cands += typed
                    cands += history
                    prefs.getString("server_url", null)?.let { cands += it }
                    LanDiscover.findFirst(cands)
                }
                if (found == null) {
                    binding.txtStatus.text = "没扫到。确认电脑已开「工作归档」、手机同一 WiFi。"
                    Toast.makeText(this@MainActivity, "未发现服务", Toast.LENGTH_LONG).show()
                } else {
                    binding.edtServer.setText(found.removePrefix("http://").removePrefix("https://"))
                    prefs.edit().putString("server_url", found).apply()
                    Toast.makeText(this@MainActivity, "找到 $found", Toast.LENGTH_SHORT).show()
                    refreshLanIndex(found)
                }
            } catch (e: Exception) {
                binding.txtStatus.text = "扫描失败：${e.message}"
            }
        }
    }

    private fun bindChips() {
        listOf(
            binding.chipAll to "all",
            binding.chipFav to "fav",
            binding.chipPdf to "pdf",
            binding.chipWeek to "week",
        ).forEach { (view, key) ->
            view.setOnClickListener {
                activeFilter = key
                updateChipStyles()
                applyFilterFast()
            }
        }
        updateChipStyles()
    }

    private fun updateChipStyles() {
        styleChip(binding.chipAll, activeFilter == "all")
        styleChip(binding.chipFav, activeFilter == "fav")
        styleChip(binding.chipPdf, activeFilter == "pdf")
        styleChip(binding.chipWeek, activeFilter == "week")
    }

    private fun styleChip(view: TextView, on: Boolean) {
        view.setBackgroundResource(if (on) R.drawable.bg_chip_on else R.drawable.bg_chip)
        view.setTextColor(if (on) 0xFFFFFFFF.toInt() else 0xFF1A2229.toInt())
    }

    private fun styleModeChip(view: TextView, on: Boolean) {
        view.setBackgroundResource(if (on) R.drawable.bg_mode_on else R.drawable.bg_mode_off)
        view.setTextColor(if (on) 0xFF2F4F6B.toInt() else 0xFFFFFFFF.toInt())
    }

    private fun refreshCloudRoot() {
        val creds = nutstoreCreds()
        binding.txtStatus.text = "正在登录坚果云并查找「工作归档」…"
        lifecycleScope.launch {
            try {
                val (resolved, children, cachedMeta, cacheAt) = withContext(Dispatchers.IO) {
                    val path = NutstoreDavClient.resolveArchiveRel(creds)
                    val fixed = creds.copy(archiveRel = path)
                    val kids = NutstoreDavClient.listChildren(fixed, "")
                    val snap = CloudMetaCache.load(this@MainActivity, fixed.user, path)
                    Quadruple(path, kids, snap?.items.orEmpty(), snap?.at ?: 0L)
                }
                // 写回探测到的真实路径
                val pathLabel = resolved.ifBlank { "（坚果云根）" }
                prefs.edit().putString("nutstore_root", resolved).apply()
                binding.edtRoot.setText(if (resolved.isEmpty()) "" else resolved)
                cloudMeta = cachedMeta
                cloudSearchFiles = emptyList()
                rootProjects = children.filter { it.isFolder }.map { it.name }.sorted()
                spineAdapter.submit(rootProjects, activeProject)
                val tagHint = when {
                    cachedMeta.isEmpty() -> "标签加载中"
                    CloudMetaCache.isFresh(cacheAt) -> "标签 ${cachedMeta.size}"
                    else -> "标签缓存 ${cachedMeta.size}"
                }
                markConnected("坚果云 · $pathLabel · $tagHint · 只读")
                applyFolderChildren(children)
                Toast.makeText(
                    this@MainActivity,
                    if (cachedMeta.isEmpty()) "已登录（路径 $pathLabel），正在同步标签…"
                    else "已登录，先用本地标签缓存",
                    Toast.LENGTH_SHORT,
                ).show()
                // 后台拉最新 meta；过期或空缓存时必拉，新鲜缓存也轻量刷新
                reloadCloudMeta(showToast = false)
            } catch (e: Exception) {
                connected = false
                applySetupVisibility()
                binding.txtStatus.text = "连接失败：${e.message}"
                Toast.makeText(this@MainActivity, e.message ?: "连接失败", Toast.LENGTH_LONG).show()
            }
        }
    }

    private data class Quadruple<A, B, C, D>(val first: A, val second: B, val third: C, val fourth: D)

    /** 全量拉取云端标签索引并落盘；短按刷新不走这里。 */
    private fun reloadCloudMeta(showToast: Boolean) {
        if (connectMode != "cloud" || !connected) return
        val creds = nutstoreCreds()
        if (showToast) binding.txtStatus.text = "正在同步云端标签…"
        lifecycleScope.launch {
            try {
                val meta = withContext(Dispatchers.IO) {
                    val m = NutstoreDavClient.loadMetaIndex(creds)
                    CloudMetaCache.save(this@MainActivity, creds.user, creds.archiveRel, m)
                    m
                }
                cloudMeta = meta
                cloudSearchFiles = emptyList()
                // 用新标签重绘当前夹
                if (folderEntries.isNotEmpty()) {
                    folderEntries = folderEntries.map { e ->
                        val m = meta[e.path]
                        e.copy(
                            tags = m?.tags.orEmpty(),
                            note = m?.note.orEmpty(),
                            favorite = e.path in localFavs() || m?.favorite == true,
                        )
                    }
                    applyFilterFast()
                }
                val pathLabel = creds.archiveRel.ifBlank { "（坚果云根）" }
                binding.txtStatus.text = "坚果云 · $pathLabel · 标签 ${meta.size} · 只读"
                if (showToast) {
                    Toast.makeText(
                        this@MainActivity,
                        "标签已同步 ${meta.size} 条",
                        Toast.LENGTH_SHORT,
                    ).show()
                }
            } catch (e: Exception) {
                if (showToast) {
                    Toast.makeText(
                        this@MainActivity,
                        e.message ?: "同步标签失败",
                        Toast.LENGTH_LONG,
                    ).show()
                }
            }
        }
    }

    private fun refreshLanIndex(url: String) {
        binding.txtStatus.text = "正在连接电脑…"
        lifecycleScope.launch {
            try {
                val index = withContext(Dispatchers.IO) { ApiClient.fetchIndex(url) }
                val favs = localFavs()
                lanFiles = index.entries.map { e ->
                    ArchiveEntry(
                        path = e.path,
                        name = e.name.ifBlank { e.path.substringAfterLast('/') },
                        project = e.project,
                        tags = e.tags,
                        note = e.note,
                        favorite = e.path in favs || e.favorite,
                        mtime = e.mtime,
                        size = e.size,
                        ext = e.ext,
                        isFolder = false,
                    )
                }
                rootProjects = lanFiles.map { it.project }.filter { it.isNotBlank() }.distinct().sorted()
                spineAdapter.submit(rootProjects, activeProject)
                pushLanHistory(url)
                markConnected("局域网 · ${url.removePrefix("http://")} · 只读")
                loadFolderFromLan()
                Toast.makeText(this@MainActivity, "已连接电脑", Toast.LENGTH_SHORT).show()
            } catch (e: Exception) {
                connected = false
                applySetupVisibility()
                binding.txtStatus.text = "连接失败：${e.message}"
                Toast.makeText(this@MainActivity, e.message ?: "连接失败", Toast.LENGTH_LONG).show()
            }
        }
    }

    private fun loadFolder(forceRemote: Boolean = false) {
        if (connectMode == "lan") {
            if (forceRemote) {
                val url = serverUrl()
                if (url.isNotBlank()) refreshLanIndex(url)
            } else {
                loadFolderFromLan()
            }
            return
        }
        val creds = nutstoreCreds()
        binding.txtStatus.text = if (forceRemote) "刷新当前夹…" else "加载文件夹…"
        lifecycleScope.launch {
            try {
                // 短按刷新只重拉当前夹目录；标签用内存/本地缓存，不全量下 meta
                val children = withContext(Dispatchers.IO) {
                    NutstoreDavClient.listChildren(creds, folderPrefix)
                }
                if (cloudMeta.isEmpty()) {
                    val snap = withContext(Dispatchers.IO) {
                        CloudMetaCache.load(this@MainActivity, creds.user, creds.archiveRel)
                    }
                    if (snap != null) cloudMeta = snap.items
                }
                if (folderPrefix.isEmpty()) {
                    rootProjects = children.filter { it.isFolder }.map { it.name }.sorted()
                    spineAdapter.submit(rootProjects, activeProject)
                }
                applyFolderChildren(children)
                if (cloudMeta.isEmpty()) {
                    reloadCloudMeta(showToast = false)
                }
            } catch (e: Exception) {
                binding.txtStatus.text = "加载失败：${e.message}"
                Toast.makeText(this@MainActivity, e.message ?: "加载失败", Toast.LENGTH_LONG).show()
            }
        }
    }

    private fun applyFolderChildren(children: List<NutstoreDavClient.ChildItem>) {
        val favs = localFavs()
        folderEntries = children.map { c ->
            val m = cloudMeta[c.path]
            ArchiveEntry(
                path = c.path,
                name = c.name,
                project = c.project,
                tags = m?.tags.orEmpty(),
                note = m?.note.orEmpty(),
                favorite = c.path in favs || m?.favorite == true,
                mtime = c.mtime,
                size = c.size,
                ext = c.ext,
                isFolder = c.isFolder,
            )
        }
        updateBreadcrumb()
        applyFilterFast()
    }

    private fun loadFolderFromLan() {
        val prefix = folderPrefix.trim().trim('/')
        val folders = linkedMapOf<String, ArchiveEntry>()
        val files = mutableListOf<ArchiveEntry>()
        for (e in lanFiles) {
            val path = e.path.trim('/')
            if (prefix.isEmpty()) {
                val first = path.substringBefore('/', missingDelimiterValue = "")
                if (first.isEmpty()) continue
                if ('/' in path) {
                    folders.putIfAbsent(
                        first,
                        ArchiveEntry(
                            path = first,
                            name = first,
                            project = first,
                            tags = emptyList(),
                            note = "",
                            favorite = false,
                            isFolder = true,
                        ),
                    )
                } else {
                    files += e
                }
            } else {
                if (!path.startsWith("$prefix/")) continue
                val rest = path.removePrefix("$prefix/")
                if ('/' in rest) {
                    val name = rest.substringBefore('/')
                    val folderPath = "$prefix/$name"
                    folders.putIfAbsent(
                        name,
                        ArchiveEntry(
                            path = folderPath,
                            name = name,
                            project = e.project,
                            tags = emptyList(),
                            note = "",
                            favorite = false,
                            isFolder = true,
                        ),
                    )
                } else {
                    files += e
                }
            }
        }
        folderEntries = folders.values.toList() + files.sortedBy { it.name.lowercase() }
        if (prefix.isEmpty()) {
            rootProjects = folders.keys.sorted()
            spineAdapter.submit(rootProjects, activeProject)
        }
        updateBreadcrumb()
        applyFilterFast()
    }

    private fun updateBreadcrumb() {
        val path = if (folderPrefix.isBlank()) "/" else "/$folderPrefix"
        binding.txtFolderPath.text = path
        binding.btnUp.visibility = if (folderPrefix.isBlank()) View.GONE else View.VISIBLE
        binding.txtTitle.text = when {
            folderPrefix.isBlank() -> "工作归档 · 全部"
            else -> "工作归档 · ${folderPrefix.substringAfterLast('/')}"
        }
    }

    private fun goUp() {
        if (folderPrefix.isBlank()) return
        folderPrefix = folderPrefix.substringBeforeLast('/', missingDelimiterValue = "")
        activeProject = folderPrefix.substringBefore('/', missingDelimiterValue = folderPrefix)
            .takeIf { folderPrefix.isNotEmpty() && !folderPrefix.contains('/') } ?: ""
        if (folderPrefix.isEmpty()) activeProject = ""
        spineAdapter.submit(rootProjects, activeProject)
        loadFolder()
    }

    private fun onEntryClick(entry: ArchiveEntry) {
        if (entry.isFolder) {
            folderPrefix = entry.path.trim('/')
            activeProject = folderPrefix.substringBefore('/')
            spineAdapter.submit(rootProjects, activeProject)
            loadFolder()
        } else {
            downloadAndOpen(entry)
        }
    }

    private fun scheduleFilter() {
        filterRunnable?.let { filterHandler.removeCallbacks(it) }
        val r = Runnable { applyFilterFast() }
        filterRunnable = r
        filterHandler.postDelayed(r, 40L)
    }

    private fun applyFilterFast() {
        val q = binding.edtSearch.text?.toString()?.trim()?.lowercase().orEmpty()
        if (q.isNotEmpty()) {
            applySearchMode(q)
            return
        }
        val weekAgo = System.currentTimeMillis() - 7L * 86400_000L
        val filtered = ArrayList<ArchiveEntry>(folderEntries.size)
        for (e in folderEntries) {
            when (activeFilter) {
                "fav" -> if (e.isFolder || !e.favorite) continue
                "pdf" -> if (e.isFolder || !e.name.lowercase().endsWith(".pdf")) continue
                "week" -> if (e.isFolder || e.mtime < weekAgo) continue
            }
            filtered += e
        }
        filtered.sortWith(compareBy<ArchiveEntry> { !it.isFolder }.thenBy { it.name.lowercase() })
        searchBlobs = filtered.map { "" }
        adapter.submit(filtered)
        val folders = filtered.count { it.isFolder }
        val files = filtered.size - folders
        val modeLabel = if (connectMode == "cloud") "坚果云" else "局域网"
        binding.txtStatus.text = if (filtered.isEmpty()) {
            if (connectMode == "cloud") getString(R.string.empty_cloud) else getString(R.string.empty_lan)
        } else {
            "文件夹 $folders · 文件 $files · $modeLabel · 只读"
        }
    }

    private fun applySearchMode(q: String) {
        val parts = q.split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (connectMode == "cloud" && cloudSearchFiles.isEmpty()) {
            binding.txtStatus.text = "正在扫描云端以便搜索…"
            lifecycleScope.launch {
                try {
                    val remote = withContext(Dispatchers.IO) {
                        if (cloudMeta.isEmpty()) {
                            cloudMeta = NutstoreDavClient.loadMetaIndex(nutstoreCreds())
                        }
                        NutstoreDavClient.listArchiveFiles(nutstoreCreds(), cloudMeta)
                    }
                    val favs = localFavs()
                    cloudSearchFiles = remote.map { e ->
                        ArchiveEntry(
                            path = e.path,
                            name = e.name,
                            project = e.project,
                            tags = e.tags,
                            note = e.note,
                            favorite = e.path in favs || e.favorite,
                            mtime = e.mtime,
                            size = e.size,
                            ext = e.ext,
                            isFolder = false,
                        )
                    }
                    applySearchMode(q)
                } catch (e: Exception) {
                    binding.txtStatus.text = "搜索失败：${e.message}"
                }
            }
            return
        }
        val source = if (connectMode == "lan") lanFiles else cloudSearchFiles
        val weekAgo = System.currentTimeMillis() - 7L * 86400_000L
        val filtered = source.filter { e ->
            when (activeFilter) {
                "fav" -> e.favorite
                "pdf" -> e.name.lowercase().endsWith(".pdf")
                "week" -> e.mtime >= weekAgo
                else -> true
            } && run {
                val blob = listOf(e.name, e.path, e.project, e.note, e.tags.joinToString(" "))
                    .joinToString(" ").lowercase()
                parts.all { it in blob }
            } && (activeProject.isEmpty() || e.project == activeProject || e.path.startsWith("$activeProject/"))
        }
        adapter.submit(filtered)
        binding.txtStatus.text = "搜索到 ${filtered.size} 个文件"
    }

    private fun showEntryActions(entry: ArchiveEntry) {
        if (entry.isFolder) return
        val items = arrayOf(
            if (entry.favorite) "取消本机收藏" else "本机收藏",
            "下载打开",
        )
        AlertDialog.Builder(this)
            .setTitle(entry.name)
            .setItems(items) { _, which ->
                when (which) {
                    0 -> toggleFavorite(entry)
                    1 -> downloadAndOpen(entry)
                }
            }
            .show()
    }

    private fun toggleFavorite(entry: ArchiveEntry) {
        val set = localFavs()
        if (entry.path in set) set.remove(entry.path) else set.add(entry.path)
        saveLocalFavs(set)
        folderEntries = folderEntries.map {
            if (it.path == entry.path) it.copy(favorite = it.path in set) else it
        }
        lanFiles = lanFiles.map {
            if (it.path == entry.path) it.copy(favorite = it.path in set) else it
        }
        cloudSearchFiles = cloudSearchFiles.map {
            if (it.path == entry.path) it.copy(favorite = it.path in set) else it
        }
        applyFilterFast()
        Toast.makeText(
            this,
            if (entry.path in set) "已本机收藏（不上传）" else "已取消收藏",
            Toast.LENGTH_SHORT,
        ).show()
    }

    private fun guessMime(name: String): String {
        val ext = name.substringAfterLast('.', "").lowercase()
        return MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) ?: "*/*"
    }

    private fun downloadAndOpen(entry: ArchiveEntry) {
        binding.txtStatus.text = "下载中：${entry.name}"
        lifecycleScope.launch {
            try {
                val file = withContext(Dispatchers.IO) {
                    val safe = entry.path.replace('/', '_').replace('\\', '_')
                    val dest = File(cacheDir, "dl/$safe")
                    if (dest.exists() && dest.length() > 0L) {
                        dest
                    } else if (connectMode == "cloud") {
                        NutstoreDavClient.downloadToFile(nutstoreCreds(), entry.path, dest)
                    } else {
                        ApiClient.downloadToFile(serverUrl(), entry.path, dest)
                    }
                }
                val uri = FileProvider.getUriForFile(
                    this@MainActivity,
                    "$packageName.fileprovider",
                    file,
                )
                val intent = Intent(Intent.ACTION_VIEW).apply {
                    setDataAndType(uri, guessMime(entry.name))
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                startActivity(Intent.createChooser(intent, entry.name))
                applyFilterFast()
            } catch (e: Exception) {
                Toast.makeText(this@MainActivity, "打开失败：${e.message}", Toast.LENGTH_LONG).show()
                applyFilterFast()
            }
        }
    }
}
