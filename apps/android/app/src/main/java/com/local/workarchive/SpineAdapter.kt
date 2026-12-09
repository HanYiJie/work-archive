package com.local.workarchive

import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.LayoutInflater
import android.view.ViewGroup
import androidx.recyclerview.widget.RecyclerView
import com.local.workarchive.databinding.ItemSpineBinding

class SpineAdapter(
    private val onClick: (String) -> Unit,
) : RecyclerView.Adapter<SpineAdapter.VH>() {
    private val items = mutableListOf<String>() // first is "" for 全部
    private var selected = ""

    private val tones = intArrayOf(
        0xFF3D5C4D.toInt(),
        0xFF8B4A2B.toInt(),
        0xFF2F4F6B.toInt(),
        0xFF5A4A6B.toInt(),
        0xFF4A5C3D.toInt(),
        0xFF6B3D3D.toInt(),
    )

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
        holder.bind(items[position], position)
    }

    inner class VH(private val binding: ItemSpineBinding) : RecyclerView.ViewHolder(binding.root) {
        fun bind(key: String, position: Int) {
            val label = if (key.isEmpty()) "全部" else key
            binding.txtSpine.text = if (label.length > 8) label.take(8) else label
            binding.txtSpine.rotation = -90f
            val selectedNow = key == selected
            val bg = GradientDrawable().apply {
                cornerRadii = floatArrayOf(16f, 16f, 0f, 0f, 0f, 0f, 16f, 16f)
                setColor(tones[position % tones.size])
                if (selectedNow) {
                    setStroke(4, Color.parseColor("#F2C14E"))
                }
            }
            binding.root.background = bg
            binding.txtSpine.setBackgroundColor(Color.TRANSPARENT)
            binding.txtSpine.setTextColor(Color.parseColor("#F5EFE6"))
            binding.root.alpha = if (selectedNow) 1f else 0.85f
            binding.root.setOnClickListener { onClick(key) }
        }
    }
}
