import Foundation
import SwiftUI

/// Raw values match the local Android condition codes. No value is inferred from sensors.
struct SkiConditions: Codable, Equatable, Sendable {
    enum Grade: String, Codable, CaseIterable {
        case unspecified = "UNSPECIFIED", beginner = "BEGINNER", intermediate = "INTERMEDIATE"
        case advanced = "ADVANCED", expert = "EXPERT"
        var label: String {
            switch self {
            case .unspecified: "未指定"
            case .beginner: "初級"
            case .intermediate: "中級"
            case .advanced: "上級"
            case .expert: "最上級"
            }
        }
    }

    enum Snow: String, Codable, CaseIterable {
        case unspecified = "UNSPECIFIED", groomed = "GROOMED", powder = "POWDER", hard = "HARD"
        case ice = "ICE", wet = "WET", granular = "GRANULAR", mixed = "MIXED"
        var label: String {
            switch self {
            case .unspecified: "未指定"
            case .groomed: "圧雪"
            case .powder: "新雪"
            case .hard: "硬い雪"
            case .ice: "アイスバーン"
            case .wet: "湿雪"
            case .granular: "ざらめ雪"
            case .mixed: "混在"
            }
        }
    }

    enum Weather: String, Codable, CaseIterable {
        case unspecified = "UNSPECIFIED", clear = "CLEAR", cloudy = "CLOUDY", snow = "SNOW"
        case rain = "RAIN", fog = "FOG", mixed = "MIXED"
        var label: String {
            switch self {
            case .unspecified: "未指定"
            case .clear: "晴れ"
            case .cloudy: "曇り"
            case .snow: "雪"
            case .rain: "雨"
            case .fog: "霧"
            case .mixed: "変化あり"
            }
        }
    }

    enum Crowding: String, Codable, CaseIterable {
        case unspecified = "UNSPECIFIED", quiet = "QUIET", moderate = "MODERATE", busy = "BUSY"
        var label: String {
            switch self {
            case .unspecified: "未指定"
            case .quiet: "空いている"
            case .moderate: "普通"
            case .busy: "混んでいる"
            }
        }
    }

    var area = ""
    var course = ""
    var skis = ""
    var grade = Grade.unspecified
    var snow = Snow.unspecified
    var weather = Weather.unspecified
    var crowding = Crowding.unspecified

    var trimmed: Self {
        var value = self
        value.area = area.trimmingCharacters(in: .whitespacesAndNewlines)
        value.course = course.trimmingCharacters(in: .whitespacesAndNewlines)
        value.skis = skis.trimmingCharacters(in: .whitespacesAndNewlines)
        return value
    }

    var issue: String? {
        for (name, field) in [("スキー場", area), ("コース", course), ("スキー板", skis)] {
            if field.contains(where: \.isNewline) { return "\(name)は1行にしてください。" }
            if field.utf16.count > 60 { return "\(name)は60文字以内にしてください。" }
        }
        return nil
    }
}

struct ConditionFields: View {
    @Binding var conditions: SkiConditions
    @Environment(\.dynamicTypeSize) private var size
    @State private var clearing = false
    @State private var expanded: Bool
    @Environment(\.colorScheme) private var scheme

    init(conditions: Binding<SkiConditions>, expanded: Bool = false) {
        _conditions = conditions
        _expanded = State(initialValue: expanded)
    }

    private var action: String {
        if expanded { return "滑走条件を閉じる" }
        return conditions.trimmed == SkiConditions() ? "滑走条件を追加" : "滑走条件を編集"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Button { expanded.toggle() } label: {
                Label(action, systemImage: expanded ? "chevron.up" : "chevron.down")
                    .font(.headline).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain).foregroundStyle(PhonePalette(scheme).teal)
            .accessibilityIdentifier("toggleConditions")
            if expanded {
                Text("すべて任意です。記録全体の主な条件を選び、途中で変わったことはメモに残せます。")
                    .font(.subheadline)
                input("スキー場", $conditions.area, "skiArea")
                input("コース", $conditions.course, "skiCourse")
                choice("斜面の難易度", $conditions.grade, "skiGrade", \.label)
                choice("雪質", $conditions.snow, "skiSnow", \.label)
                choice("天候", $conditions.weather, "skiWeather", \.label)
                choice("混雑", $conditions.crowding, "skiCrowding", \.label)
                input("スキー板", $conditions.skis, "skis")
                Button("滑走条件の入力を消す", role: .destructive) { clearing = true }
                    .disabled(conditions == SkiConditions())
                    .frame(minHeight: 44).accessibilityIdentifier("clearConditions")
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .alert("滑走条件の入力を消しますか？", isPresented: $clearing) {
            Button("入力を消す", role: .destructive) { conditions = SkiConditions() }
            Button("キャンセル", role: .cancel) {}
        } message: {
            Text("タイトルとメモは残ります。保存するまで記録には反映されません。")
        }
    }

    private func input(_ name: String, _ value: Binding<String>, _ id: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(name).font(.headline)
            TextField("60文字まで", text: value)
                .textFieldStyle(.plain).autocorrectionDisabled()
                .accessibilityLabel(name).accessibilityIdentifier(id)
                .padding(12).frame(minHeight: 48).background(Color.primary.opacity(0.06))
                .clipShape(RoundedRectangle(cornerRadius: 10))
        }
    }

    private func choice<T: CaseIterable & Hashable>(_ title: String, _ value: Binding<T>,
                                                     _ id: String, _ label: KeyPath<T, String>) -> some View {
        let layout = size.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(HStackLayout())
        return layout {
            Text(title).font(.headline)
            if !size.isAccessibilitySize { Spacer() }
            Picker(title, selection: value) {
                ForEach(Array(T.allCases), id: \.self) { item in
                    Text(item[keyPath: label]).tag(item)
                }
            }
            .pickerStyle(.menu).labelsHidden().accessibilityLabel(title)
            .accessibilityIdentifier(id).frame(minHeight: 44)
        }
    }
}
