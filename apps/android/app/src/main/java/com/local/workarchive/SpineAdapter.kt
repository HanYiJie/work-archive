package com.local.workarchive

import android.view.LayoutInflater
import android.view.ViewGroup
import androidx.core.content.ContextCompat
import androidx.recyclerview.widget.RecyclerView
import com.local.workarchive.databinding.ItemSpineBinding

class SpineAdapter(
    private val onClick: (String) -> Unit,
) : RecyclerView.Adapter<SpineAdapter.VH>() {
    private val items = mutableListOf<String>() // first is "" for 全部
    private var selected = ""

    fun submit(projects: List<String>, selectedKey: String) {
        items.clear()
        items += ""
        items += projects
        selected = selectedKey
        notifyDataSetChanged()
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
        val binding = ItemSpineBinding.inflate(LayoutInflater.from(parent.context), parent, false)
        return VH(binding)
    }

    override fun getItemCount(): Int = items.size

    override fun onBindViewHolder(holder: VH, position: Int) {
        holder.bind(items[position])
    }

    inner class VH(private val binding: ItemSpineBinding) : RecyclerView.ViewHolder(binding.root) {
        fun bind(key: String) {
            val label = if (key.isEmpty()) "全部" else key
            binding.txtSpine.text = label
            val on = key == selected
            binding.txtSpine.setBackgroundResource(if (on) R.drawable.bg_chip_on else R.drawable.bg_chip)
            binding.txtSpine.setTextColor(
                ContextCompat.getColor(
                    binding.root.context,
                    if (on) R.color.c_white else R.color.c_ink,
                ),
            )
            binding.root.setOnClickListener { onClick(key) }
        }
    }
}
