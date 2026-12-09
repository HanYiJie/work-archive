package com.local.workarchive

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.TextWatcher
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.documentfile.provider.DocumentFile
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.LinearLayoutManager
import com.local.workarchive.databinding.ActivityMainBinding
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainActivity : AppCompatActivity() {
    private lateinit var binding: ActivityMainBinding
    private lateinit var adapter: EntryAdapter
    private lateinit var spineAdapter: SpineAdapter

    private var allEntries: List<ArchiveEntry> = emptyList()
    private var searchBlobs: List<String> = emptyList()
    private var activeProject: String = ""
    private var activeFilter: String = "all" // all | fav | pdf | week
    private val filterHandler = Handler(Looper.getMainLooper())
    private var filterRunnable: Runnable? = null

    private val prefs by lazy { getSharedPreferences("work_archive", MODE_PRIVATE) }

    private val openTree = registerForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri == null) return@registerForActivityResult
        contentResolver.takePersistableUriPermission(
            uri,
            Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION,
        )
        prefs.edit().putString("tree_uri", uri.toString()).apply()
        binding.txtRoot.text = friendlyRoot(uri)
        refresh()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        adapter = EntryAdapter(
            onClick = { entry -> openEntry(entry) },
            onLongClick = { entry -> showEntryActions(entry) },
        )
        binding.recycler.layoutManager = LinearLayoutManager(this)
        binding.recycler.adapter = adapter

        spineAdapter = SpineAdapter { key ->
            activeProject = key
            binding.txtTitle.text = if (key.isEmpty()) "全部" else key
            spineAdapter.submit(projects(), activeProject)
            applyFilterFast()
        }
        binding.spineList.layoutManager = LinearLayoutManager(this)
        binding.spineList.adapter = spineAdapter

        binding.txtRoot.setOnClickListener { openTree.launch(null) }
        binding.btnPick.setOnClickListener { openTree.launch(null) }
        binding.btnRefresh.setOnClickListener { refresh() }

        bindChips()

        binding.edtSearch.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) { scheduleFilter() }
        })

        val saved = prefs.getString("tree_uri", null)
        if (saved != null) {
            val uri = Uri.parse(saved)
            binding.txtRoot.text = friendlyRoot(uri)
            refresh()
        } else {
            binding.txtStatus.text = getString(R.string.empty)
            spineAdapter.submit(emptyList(), "")
        }
    }

    private fun bindChips() {
        val chips = listOf(
            binding.chipAll to "all",
            binding.chipFav to "fav",
            binding.chipPdf to "pdf",
            binding.chipWeek to "week",
        )
        chips.forEach { (view, key) ->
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
        view.setTextColor(
            ContextCompat.getColor(this, if (on) android.R.color.white else android.R.color.black),
        )
        if (!on) view.setTextColor(0xFF1A1714.toInt())
        if (on) view.setTextColor(0xFFFFFFFF.toInt())
    }

    private fun projects(): List<String> =
        allEntries.map { it.project }.filter { it.isNotBlank() }.distinct().sorted()

    private fun friendlyRoot(uri: Uri): String {
        val name = DocumentFile.fromTreeUri(this, uri)?.name
        return if (!name.isNullOrBlank()) name else "已连接归档目录（点此更换）"
    }

    private fun refresh() {
        val saved = prefs.getString("tree_uri", null) ?: run {
            Toast.makeText(this, R.string.pick_folder, Toast.LENGTH_SHORT).show()
            return
        }
        val uri = Uri.parse(saved)
        binding.txtStatus.text = "扫描中…"
        lifecycleScope.launch {
            val list = withContext(Dispatchers.IO) {
                ArchiveRepository.scan(this@MainActivity, uri)
            }
            allEntries = list
            searchBlobs = list.map { e ->
                listOf(e.name, e.path, e.project, e.note, e.tags.joinToString(" "))
                    .joinToString(" ")
                    .lowercase()
            }
            if (activeProject.isNotEmpty() && activeProject !in projects()) activeProject = ""
            binding.txtTitle.text = if (activeProject.isEmpty()) "全部" else activeProject
            spineAdapter.submit(projects(), activeProject)
            applyFilterFast()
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
        val parts = if (q.isEmpty()) emptyList() else q.split(Regex("\\s+")).filter { it.isNotEmpty() }
        val weekAgo = System.currentTimeMillis() - 7L * 86400_000L
        val filtered = ArrayList<ArchiveEntry>(allEntries.size)
        for (i in allEntries.indices) {
            val e = allEntries[i]
            if (activeProject.isNotEmpty() && e.project != activeProject) continue
            when (activeFilter) {
                "fav" -> if (!e.favorite) continue
                "pdf" -> if (!e.name.lowercase().endsWith(".pdf")) continue
                "week" -> if (e.mtime < weekAgo) continue
            }
            if (parts.isNotEmpty()) {
                val blob = searchBlobs[i]
                if (!parts.all { part -> part in blob }) continue
            }
            filtered += e
        }
        adapter.submit(filtered)
        val favCount = allEntries.count { it.favorite }
        binding.txtStatus.text = if (allEntries.isEmpty()) {
            getString(R.string.empty)
        } else {
            "显示 ${filtered.size} / ${allEntries.size} · 收藏 $favCount"
        }
    }

    private fun showEntryActions(entry: ArchiveEntry) {
        val items = arrayOf(
            if (entry.favorite) "取消收藏" else "收藏",
            "编辑标签/备注",
            "打开",
        )
        AlertDialog.Builder(this)
            .setTitle(entry.name)
            .setItems(items) { _, which ->
                when (which) {
                    0 -> toggleFavorite(entry)
                    1 -> editMeta(entry)
                    2 -> openEntry(entry)
                }
            }
            .show()
    }

    private fun toggleFavorite(entry: ArchiveEntry) {
        saveMeta(
            entry.copy(favorite = !entry.favorite),
            toast = if (!entry.favorite) "已收藏" else "已取消收藏",
        )
    }

    private fun editMeta(entry: ArchiveEntry) {
        val pad = (16 * resources.displayMetrics.density).toInt()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad / 2, pad, 0)
        }
        val tagsInput = EditText(this).apply {
            hint = "标签（逗号分隔）"
            setText(entry.tags.joinToString(", "))
        }
        val noteInput = EditText(this).apply {
            hint = "备注"
            setText(entry.note)
            minLines = 2
        }
        box.addView(tagsInput)
        box.addView(noteInput)
        AlertDialog.Builder(this)
            .setTitle("编辑 · ${entry.name}")
            .setView(box)
            .setNegativeButton("取消", null)
            .setPositiveButton("保存") { _, _ ->
                val tags = tagsInput.text.toString()
                    .split(',', '，')
                    .map { it.trim() }
                    .filter { it.isNotEmpty() }
                saveMeta(
                    entry.copy(tags = tags, note = noteInput.text.toString()),
                    toast = "已保存",
                )
            }
            .show()
    }

    private fun saveMeta(entry: ArchiveEntry, toast: String) {
        val saved = prefs.getString("tree_uri", null) ?: return
        val uri = Uri.parse(saved)
        lifecycleScope.launch {
            withContext(Dispatchers.IO) {
                ArchiveRepository.saveMeta(
                    this@MainActivity,
                    uri,
                    EntryMeta(
                        path = entry.path,
                        tags = entry.tags,
                        note = entry.note,
                        favorite = entry.favorite,
                    ),
                )
            }
            Toast.makeText(this@MainActivity, toast, Toast.LENGTH_SHORT).show()
            refresh()
        }
    }

    private fun openEntry(entry: ArchiveEntry) {
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(entry.uri, entry.mime ?: "*/*")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        try {
            startActivity(Intent.createChooser(intent, entry.name))
        } catch (_: Exception) {
            try {
                val view = Intent(Intent.ACTION_VIEW, entry.uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                startActivity(view)
            } catch (e: Exception) {
                Toast.makeText(this, "无法打开：${e.message}", Toast.LENGTH_SHORT).show()
            }
        }
    }
}
