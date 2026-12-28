package com.snkisk.ski

import org.json.JSONObject

// Enum names are part of the local format. Display order and wording may change.
internal enum class SlopeGrade(val label: String) {
    UNSPECIFIED("未指定"), BEGINNER("初級"), INTERMEDIATE("中級"), ADVANCED("上級"), EXPERT("最上級")
}

internal enum class SnowSurface(val label: String) {
    UNSPECIFIED("未指定"), GROOMED("圧雪"), POWDER("新雪"), HARD("硬い雪"), ICE("アイスバーン"),
    WET("湿雪"), GRANULAR("ざらめ雪"), MIXED("混在")
}

internal enum class SkiWeather(val label: String) {
    UNSPECIFIED("未指定"), CLEAR("晴れ"), CLOUDY("曇り"), SNOW("雪"), RAIN("雨"), FOG("霧"), MIXED("変化あり")
}

internal enum class Crowding(val label: String) {
    UNSPECIFIED("未指定"), QUIET("空いている"), MODERATE("普通"), BUSY("混んでいる")
}

internal data class SkiConditions(
    val area: String = "",
    val course: String = "",
    val skis: String = "",
    val grade: SlopeGrade = SlopeGrade.UNSPECIFIED,
    val surface: SnowSurface = SnowSurface.UNSPECIFIED,
    val weather: SkiWeather = SkiWeather.UNSPECIFIED,
    val crowding: Crowding = Crowding.UNSPECIFIED
) {
    val empty get() = area.isBlank() && course.isBlank() && skis.isBlank() &&
        grade == SlopeGrade.UNSPECIFIED && surface == SnowSurface.UNSPECIFIED &&
        weather == SkiWeather.UNSPECIFIED && crowding == Crowding.UNSPECIFIED

    fun trimmed() = copy(area = area.trim(), course = course.trim(), skis = skis.trim())

    fun validate() {
        for (field in listOf(area, course, skis)) {
            require(field.length <= LIMIT && field.none { it == '\r' || it == '\n' })
            require(field.toByteArray().decodeToString() == field)
        }
    }

    fun json() = JSONObject().apply {
        put("area", area)
        put("course", course)
        put("skis", skis)
        put("grade", grade.name)
        put("snow", surface.name)
        put("weather", weather.name)
        put("crowding", crowding.name)
    }

    companion object {
        const val LIMIT = 60

        fun read(data: JSONObject): SkiConditions {
            require(data.length() == 7)
            return SkiConditions(
                data.get("area") as String, data.get("course") as String, data.get("skis") as String,
                SlopeGrade.valueOf(data.get("grade") as String),
                SnowSurface.valueOf(data.get("snow") as String),
                SkiWeather.valueOf(data.get("weather") as String),
                Crowding.valueOf(data.get("crowding") as String)
            ).also { require(!it.empty) }
        }
    }
}
