package com.snkisk.ski

import android.app.AlertDialog
import android.content.Intent
import android.os.Bundle
import android.view.View

/** The list and a single saved result are separate back-stack entries. */
class PracticeHistoryActivity : PracticeScreen() {
    private val manageOnly get() = intent.getBooleanExtra("manage", false)
    private var generation = 0
    private var confirmation: AlertDialog? = null
    private var deleted = false
    private var started = false
    private var lastEntry: String? = null
    private var removal: PracticeUpdate? = null

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        removal = lastNonConfigurationInstance as? PracticeUpdate
        lastEntry = saved?.getString("focusEntry")
        deleted = saved?.getBoolean("deleted") == true
        page(R.string.practice_history)
        label(getString(R.string.practice_reading))
    }

    override fun onStart() {
        super.onStart()
        started = true
        val pending = removal
        if (pending == null) load() else observe(pending)
    }

    override fun onRetainNonConfigurationInstance(): Any? = removal

    override fun onSaveInstanceState(out: Bundle) {
        out.putString("focusEntry", lastEntry)
        out.putBoolean("deleted", deleted)
        super.onSaveInstanceState(out)
    }

    override fun onStop() {
        started = false
        removal?.observer = null
        generation++
        confirmation?.dismiss()
        super.onStop()
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != 1) return
        if (resultCode == RESULT_OK && !manageOnly) {
            setResult(RESULT_OK, data)
            finish()
        } else if (resultCode == RESULT_FIRST_USER) {
            deleted = true
            lastEntry = null
            if (started) load()
        }
    }

    private fun load() {
        val token = ++generation
        val root = noBackupFilesDir
        SessionHistory.io.execute {
            val shelf = runCatching { PracticeHistory(root).read() }.getOrNull()
            runOnUiThread {
                if (token != generation || isFinishing || isDestroyed) return@runOnUiThread
                val id = intent.getStringExtra("entry")
                when {
                    shelf == null -> problem(R.string.practice_load_error)
                    id == null -> list(shelf)
                    else -> {
                        val i = shelf.items.indexOfFirst { it.id.toString() == id }
                        if (i < 0) problem(R.string.practice_changed) else detail(shelf, i)
                    }
                }
            }
        }
    }

    private fun problem(message: Int) {
        page(R.string.practice_history)
        label(getString(message), 16, warning)
        button(R.string.practice_retry) { load() }
        button(R.string.practice_return) { finish() }
    }

    private fun title(i: Int, item: PracticeAttempt) =
        getString(R.string.practice_row, i + 1, number(item.result.score), item.plan.bpm, item.plan.beats)

    private fun list(shelf: PracticeShelf) {
        page(R.string.practice_history)
        if (deleted) {
            label(getString(R.string.practice_deleted), 16, teal)
                .accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        if (shelf.items.isEmpty()) {
            label(getString(R.string.practice_empty))
        } else {
            label(getString(R.string.practice_count, shelf.items.size, PracticeHistory.LIMIT))
        }
        button(R.string.practice_return) { finish() }
        shelf.items.forEachIndexed { i, item ->
            val id = item.id.toString()
            val row = button(title(i, item)) {
                lastEntry = id
                deleted = false
                val detail = Intent(this, PracticeHistoryActivity::class.java)
                    .putExtra("entry", id).putExtra("manage", manageOnly)
                @Suppress("DEPRECATION")
                startActivityForResult(detail, 1)
            }
            if (id == lastEntry) row.post {
                if (row.isAttachedToWindow) {
                    if (!row.isInTouchMode) row.requestFocus()
                    row.requestRectangleOnScreen(android.graphics.Rect(0, 0, row.width, row.height), true)
                }
            }
        }
    }

    private fun detail(shelf: PracticeShelf, index: Int) {
        val item = shelf.items[index]
        page(R.string.practice_history)
        label(title(index, item), 20, teal, true)
        label(getString(R.string.rhythm_combo, item.result.maxCombo), 18, bold = true)
        label(getString(R.string.rhythm_extra, item.result.unmatched), 15)
        if (!manageOnly) {
            button(R.string.practice_select, true) {
                setResult(RESULT_OK, Intent().putExtra("bpm", item.plan.bpm).putExtra("beats", item.plan.beats))
                finish()
            }
        }
        button(R.string.practice_return) { finish() }
        timing(item.result)
        button(R.string.practice_remove) {
            confirmation = AlertDialog.Builder(this)
                .setTitle(R.string.practice_confirm)
                .setMessage(getString(R.string.practice_confirm_note, title(index, item)))
                .setNegativeButton(R.string.practice_cancel, null)
                .setPositiveButton(R.string.practice_delete) { _, _ -> remove(shelf, item) }
                .show()
        }.setTextColor(warning)
    }

    private fun remove(shelf: PracticeShelf, item: PracticeAttempt) {
        if (!started || removal != null) return
        generation++
        val pending = PracticeUpdate(item, removeAt = shelf.revision)
        removal = pending
        pending.submit(noBackupFilesDir)
        observe(pending)
    }

    private fun observe(pending: PracticeUpdate) {
        page(R.string.practice_history)
        label(getString(R.string.practice_removing)).accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        pending.observer = { state ->
            if (state != PracticeUpdate.State.RUNNING && !isFinishing && !isDestroyed) {
                pending.observer = null
                removal = null
                when (state) {
                    PracticeUpdate.State.DONE -> {
                        setResult(RESULT_FIRST_USER)
                        finish()
                    }
                    PracticeUpdate.State.CHANGED -> problem(R.string.practice_changed)
                    else -> problem(R.string.practice_remove_error)
                }
            }
        }
    }
}
