package com.local.workarchive

import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.recyclerview.widget.RecyclerView
import com.local.workarchive.databinding.ItemEntryBinding

class EntryAdapter(
    private val onClick: (ArchiveEntry) -> Unit,
    private val onLongClick: (ArchiveEntry) -> Unit,
) : RecyclerView.Adapter<EntryAdapter.VH>() {
    private val items = mutableListOf<ArchiveEntry>()

    fun submit(list: List<ArchiveEntry>) {
        items.clear()
        items.addAll(list)
        notifyDataSetChanged()
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
        val binding = ItemEntryBinding.inflate(LayoutInflater.from(parent.context), parent, false)
        return VH(binding)
    }

    override fun getItemCount(): Int = items.size

    override fun onBindViewHolder(holder: VH, position: Int) {
        holder.bind(items[position], position)
    }

    inner class VH(private val binding: ItemEntryBinding) : RecyclerView.ViewHolder(binding.root) {
        fun bind(item: ArchiveEntry, position: Int) {
            val fav = if (item.favorite) " ★" else ""
            if (item.isFolder) {
                binding.txtIndex.text = "夹"
                binding.btnOpen.text = "进入"
                binding.txtPath.text = "文件夹"
            } else {
                binding.txtIndex.text = String.format("%02d", position + 1)
                binding.btnOpen.text = "打开"
                val shortPath = item.path
                    .removePrefix(item.project + "/")
                    .ifBlank { item.path }
                binding.txtPath.text = shortPath
            }
            binding.txtName.text = item.name + fav
            val tagText = buildString {
                if (item.tags.isNotEmpty()) append(item.tags.joinToString(" · "))
                if (item.note.isNotBlank()) {
                    if (isNotEmpty()) append("  |  ")
                    append(item.note)
                }
            }
            binding.txtTags.text = tagText
            binding.txtTags.visibility = if (tagText.isBlank()) View.GONE else View.VISIBLE
            binding.btnOpen.setOnClickListener { onClick(item) }
            binding.root.setOnClickListener { onClick(item) }
            binding.root.setOnLongClickListener {
                if (!item.isFolder) {
                    onLongClick(item)
                    true
                } else false
            }
        }
    }
}
