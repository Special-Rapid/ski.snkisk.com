package com.snkisk.ski

/** Latest receipt window for registered motion streams. Setup failures are separate from silence. */
data class MotionReception(
    val state: State = State.WAITING,
    val registrationFailed: Boolean = false,
    val resumeFailed: Boolean = false
) {
    enum class State { WAITING, ALL, PARTIAL, NONE }

    val warning get() = state == State.PARTIAL || state == State.NONE || registrationFailed || resumeFailed

    fun message(compact: Boolean, timing: String?): String {
        val reception = when (state) {
            State.WAITING -> "センサーの受信待ち"
            State.ALL -> null
            State.PARTIAL -> if (compact) "一部のセンサーで受信なし" else "一部のセンサーからデータが届いていません。"
            State.NONE -> if (compact) "センサーの受信なし" else "センサーからデータが届いていません。"
        }
        val failure = when {
            registrationFailed && resumeFailed -> if (compact) "登録・再開失敗" else "登録や再開に失敗したセンサーがあります。"
            registrationFailed -> if (compact) "一部登録失敗" else "一部のセンサーを登録できませんでした。"
            resumeFailed -> if (compact) "一部再開失敗" else "一部のセンサーを再開できませんでした。"
            else -> null
        }
        if (reception == null && failure == null)
            return timing ?: if (compact) "センサーのデータを端末に保存しています" else "端末内に保存中"
        val time = if (compact && timing != null) "時刻要確認" else timing
        return listOfNotNull(reception, failure, time).joinToString(if (compact) "・" else "\n")
    }
}
