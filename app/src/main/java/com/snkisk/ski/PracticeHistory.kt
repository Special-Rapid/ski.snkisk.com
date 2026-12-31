package com.snkisk.ski

import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.StandardCopyOption
import java.util.UUID
import java.util.zip.CRC32

internal data class PracticeAttempt(val id: UUID, val plan: BeatPlan, val result: PracticeResult) {
    init {
        require(result.unmatched >= 0 && result.hits.size == BeatPlan.TARGETS)
        require(result.hits.all { BeatHit.evaluate(plan, it.units) == it })
    }
}

internal class HistoryFull : IllegalStateException()
internal class HistoryChanged : IllegalStateException()
internal data class PracticeShelf(val revision: Long = 0, val items: List<PracticeAttempt> = emptyList())

/** One process, one writer. Old snapshots cannot restore deleted attempts. */
internal class PracticeHistory(privateRoot: File) {
    companion object {
        const val LIMIT = 50
        private const val FORMAT = 1
        private const val RULES = "rhythm-v1"
        private const val MISS = Int.MIN_VALUE
        private val lock = Any()
    }

    private val directory = File(privateRoot, "rhythm")
    private val file = File(directory, "history.bin")

    fun read(): PracticeShelf = synchronized(lock) {
        if (Files.notExists(file.toPath(), LinkOption.NOFOLLOW_LINKS)) return PracticeShelf()
        require(file.length() in 1L..8192L)
        val bytes = file.readBytes()
        DataInputStream(bytes.inputStream()).use { input ->
            require(input.readInt() == FORMAT && input.readUTF() == RULES)
            val revision = input.readLong()
            val count = input.readInt()
            require(count in 0..LIMIT && revision >= count)
            val items = List(count) {
                val id = UUID(input.readLong(), input.readLong())
                val plan = BeatPlan(input.readInt(), input.readInt())
                val extra = input.readInt()
                val hits = List(BeatPlan.TARGETS) {
                    BeatHit.evaluate(plan, input.readInt().takeUnless { it == MISS })
                }
                PracticeAttempt(id, plan, PracticeResult(hits, extra))
            }
            require(items.map { it.id }.distinct().size == count)
            require(input.available() == 4)
            require(input.readInt() == CRC32().apply { update(bytes, 0, bytes.size - 4) }.value.toInt())
            PracticeShelf(revision, items)
        }
    }

    fun save(expected: Long, entry: PracticeAttempt): PracticeShelf = synchronized(lock) {
        val current = read()
        val existing = current.items.find { it.id == entry.id }
        if (existing == entry) return current
        if (existing != null || expected != current.revision) throw HistoryChanged()
        if (current.items.size >= LIMIT) throw HistoryFull()
        replace(current.revision, listOf(entry) + current.items)
    }

    fun remove(expected: Long, entry: PracticeAttempt): PracticeShelf = synchronized(lock) {
        val current = read()
        if (expected != current.revision || entry !in current.items) throw HistoryChanged()
        replace(current.revision, current.items - entry)
    }

    private fun replace(before: Long, items: List<PracticeAttempt>): PracticeShelf {
        val next = PracticeShelf(Math.addExact(before, 1L), items)
        val bytes = ByteArrayOutputStream()
        DataOutputStream(bytes).use { out ->
            out.writeInt(FORMAT)
            out.writeUTF(RULES)
            out.writeLong(next.revision)
            out.writeInt(items.size)
            for (item in items) {
                out.writeLong(item.id.mostSignificantBits)
                out.writeLong(item.id.leastSignificantBits)
                out.writeInt(item.plan.bpm)
                out.writeInt(item.plan.beats)
                out.writeInt(item.result.unmatched)
                for (hit in item.result.hits) out.writeInt(hit.units ?: MISS)
            }
            out.writeInt(CRC32().apply { update(bytes.toByteArray()) }.value.toInt())
        }
        check(directory.isDirectory || directory.mkdirs())
        val temp = File(directory, "history.tmp")
        try {
            FileOutputStream(temp).use {
                bytes.writeTo(it)
                it.fd.sync()
            }
            Files.move(temp.toPath(), file.toPath(), StandardCopyOption.ATOMIC_MOVE,
                StandardCopyOption.REPLACE_EXISTING)
        } finally {
            if (temp.isFile) temp.delete()
        }
        return next
    }
}
