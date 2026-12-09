package com.local.workarchive

import android.graphics.Color
import android.view.LayoutInflater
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
        holder.bind(items[position])
    }

    private fun typeColor(name: String): Int {
        val lower = name.lowercase()
        return when {
            lower.endsWith(".pdf") -> Color.parseColor("#B54A3C")
            lower.endsWith(".doc") || lower.endsWith(".docx") || lower.endsWith(".txt") || lower.endsWith(".md") ->
                Color.parseColor("#2F5F9E")
            lower.endsWith(".xls") || lower.endsWith(".xlsx") || lower.endsWith(".csv") ->
                Color.parseColor("#2F6B45")
            else -> Color.parseColor("#6A5A4A")
        }
    }

    inner class VH(private val binding: ItemEntryBinding) : RecyclerView.ViewHolder(binding.root) {
        fun bind(item: ArchiveEntry) {
            val fav = if (item.favorite) " ★" else ""
            binding.txtName.text = item.name + fav
            binding.txtPath.text = item.path
            val tagText = buildString {
                if (item.tags.isNotEmpty()) append(item.tags.joinToString(" · "))
                if (item.note.isNotBlank()) {
                    if (isNotEmpty()) append("  |  ")
                    append(item.note)
                }
            }
            binding.txtTags.text = tagText
            binding.barType.setBackgroundColor(typeColor(item.name))
            binding.root.setOnClickListener { onClick(item) }
            binding.root.setOnLongClickListener {
                onLongClick(item)
                true
            }
        }
    }
}
