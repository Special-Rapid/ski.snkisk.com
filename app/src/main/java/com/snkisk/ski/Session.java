package com.snkisk.ski;

import java.io.*;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;

final class Session {
    private static final String HEADER = "session_id,stream_id,sequence,native_timestamp_ns,"
            + "session_elapsed_ns,received_elapsed_ns,received_utc,accuracy,status,values_native\n";
    final Path dir;
    final long start;
    private final String id = UUID.randomUUID().toString();
    private final Map<String,Stream> streams = new LinkedHashMap<>();
    private long flushed;
    private long samples;
    private long anchorNs, anchorUtcMs, clockShifts;
    private boolean sensorClockMismatch, finished, earlyReceipt, outsideSession;
    private long pauseStart = -1, pausedNs, resumedAt;
    private int pauseCount, rateChanges;
    private Rate currentRate;
    private PressureWindows pressure;
    private static final long GAP_NS = 250_000_000L;
    private static final long RECEIPT_WINDOW_NS = 2_000_000_000L;
    private long registeredAt;
    private boolean registrationFailed;

    private static final class Stream {
        BufferedWriter writer;
        final InitialSensor initial;
        long count, previous, received, anomalies, gaps, earlyReceipts;
        long pairs, pairedNs, beforePause;
        boolean hasCurrent, pauseWarning, resumeFailed, outsideSession, pauseConflict;
        long latestEvent = Long.MIN_VALUE;
        int resumeFailures;
        long reversals, duplicates, maxEarlyNs;
        boolean strictlyIncreasing = true;
        long maxInterval = Long.MIN_VALUE, maxDelay = Long.MIN_VALUE;
        Stream(BufferedWriter writer, InitialSensor initial) {
            this.writer = writer;
            this.initial = initial;
        }

        Double measuredHz() {
            if (outsideSession || pauseConflict || pairs == 0 || !strictlyIncreasing) return null;
            return pairs * 1e9 / pairedNs;
        }
    }

    Session(Path root, long start, Instant utc, boolean screenOff) throws IOException {
        this(root, start, utc, screenOff, new CaptureProfile());
    }

    Session(Path root, long start, Instant utc, boolean screenOff, CaptureProfile profile) throws IOException {
        this.start = flushed = resumedAt = start;
        currentRate = profile.getRate();
        dir = Files.createDirectory(root.resolve("ski-session-" + id));
        write("metadata.json", "{\"schema\":1,\"session_id\":\"" + id
                + "\",\"source\":\"Android SensorEvent\",\"clock\":\"elapsedRealtimeNanos\","
                + "\"app_version\":" + org.json.JSONObject.quote(BuildConfig.VERSION_NAME)
                + ",\"app_build\":" + BuildConfig.VERSION_CODE + ","
                + "\"start_ns\":\"" + start + "\",\"start_utc\":\"" + utc
                + "\",\"screen_off_enabled\":" + screenOff + "," + profile.metadataFields() + "}");
        write("events.csv", "session_elapsed_ns,event\n");
        write("device-status.csv", "session_elapsed_ns,interactive,battery_percent,power_save,available_mib,thermal_status,power_connected\n");
        write("time-anchors.csv", "session_elapsed_ns,received_utc,shift_ms\n0," + utc + ",0\n");
        anchorNs = start;
        anchorUtcMs = utc.toEpochMilli();
    }

    // Keep monotonic measurements intact when wall time is corrected or the host suspends.
    private void observeClock(long now, Instant utc) throws IOException {
        long wall = utc.toEpochMilli();
        long shift = (wall - anchorUtcMs) - (now - anchorNs) / 1_000_000L;
        if (Math.abs(shift) > 1000) {
            append("time-anchors.csv", (now-start) + "," + utc + "," + shift);
            anchorNs = now;
            anchorUtcMs = wall;
            clockShifts++;
        }
    }

    void event(long now, String label) throws IOException {
        append("events.csv", (now-start) + "," + label);
    }

    void deviceStatus(long now, Boolean interactive, DeviceStatus status) throws IOException {
        String screen = interactive == null ? "" : interactive.toString();
        append("device-status.csv", (now-start) + "," + screen + "," + status.csvFields());
    }

    private void append(String file, String row) throws IOException {
        Files.write(dir.resolve(file), (row + "\n").getBytes(java.nio.charset.StandardCharsets.UTF_8),
                StandardOpenOption.APPEND);
    }

    private void write(String file, String value) throws IOException {
        Path tmp = dir.resolve(file + ".tmp");
        Files.write(tmp, value.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        Files.move(tmp, dir.resolve(file), StandardCopyOption.ATOMIC_MOVE);
    }

    void configure(Map<String,String> capabilities) throws IOException {
        configure(capabilities, Collections.emptyMap());
    }

    void configure(Map<String,String> capabilities, Map<String,InitialSensor> initial) throws IOException {
        registrationFailed = capabilities.containsValue("failed");
        StringJoiner json = new StringJoiner(",", "{", "}");
        for (String name : capabilities.keySet()) {
            String state = capabilities.get(name);
            json.add("\"" + name + "\":\"" + state + "\"");
            if (state.equals("active")) {
                BufferedWriter writer = Files.newBufferedWriter(dir.resolve(name + ".csv"));
                streams.put(name, new Stream(writer, initial.get(name)));
                if ("pressure".equals(name)) pressure = new PressureWindows();
                writer.write(HEADER);
                writer.flush();
            }
        }
        write("sensor-capabilities.json", json.toString());
        if (streams.isEmpty()) throw new IOException("No sensors registered");
    }

    boolean paused() { return pauseStart >= 0; }

    void pause(long now) throws IOException {
        if (paused() || now <= resumedAt || pauseCount >= 2048) throw new IOException("Invalid pause");
        for (Stream s : streams.values()) {
            s.writer.flush();
            if (!s.hasCurrent) s.pauseWarning = true;
            long edge = now - (s.hasCurrent ? s.previous : resumedAt);
            if (s.count > 0) s.beforePause = Math.max(s.beforePause, edge);
            if (s.latestEvent >= now) {
                s.pauseWarning = true;
                s.pauseConflict = true;
            }
            s.hasCurrent = false;
        }
        if (pressure != null) pressure.reset();
        event(now, "pause");
        pauseStart = now;
        pauseCount++;
    }

    void resume(long now, Rate rate, java.util.function.Predicate<String> register) throws IOException {
        if (!paused() || now <= pauseStart) throw new IOException("Invalid resume");
        event(now, "resume");
        pausedNs += now - pauseStart;
        pauseStart = -1;
        resumedAt = now;
        int active = 0;
        for (Map.Entry<String, Stream> entry : streams.entrySet()) {
            Stream s = entry.getValue();
            s.resumeFailed = !register.test(entry.getKey());
            if (s.resumeFailed) {
                event(now, "resume_failed_" + entry.getKey());
                s.pauseWarning = true;
                s.resumeFailures++;
            } else active++;
        }
        if (active == 0) throw new IOException("No sensors on resume");
        if (rate != currentRate) {
            event(now, "rate_" + rate.getHz() + "hz");
            currentRate = rate;
            rateChanges++;
        }
    }

    void sample(String name, long time, long now, Instant utc, int accuracy, float[] values)
            throws IOException {
        // A registration can deliver a cached pre-resume event.
        if (paused() || (pauseCount > 0 && Math.min(time, now) < resumedAt)) return;
        Stream s = streams.get(name);
        if (s.resumeFailed) return;
        observeClock(now, utc);
        s.latestEvent = Math.max(s.latestEvent, Math.max(time, now));
        if (time < start || now < start) {
            s.outsideSession = true;
            outsideSession = true;
        }
        long delta = s.hasCurrent ? time - s.previous :
                pauseCount > 0 ? Math.max(s.beforePause, time - resumedAt) : 0;
        String status = time < start ? "before_start"
                : s.count > 0 && time < s.previous ? "reversed"
                : s.count > 0 && time == s.previous ? "duplicate"
                : delta > GAP_NS ? "gap" : "ok";
        // A future time well beyond clock jitter is not delayed delivery.
        if (time - now > 1_000_000_000L) {
            sensorClockMismatch = true;
            if ("ok".equals(status)) status = "clock_mismatch";
        }
        StringJoiner raw = new StringJoiner(" ");
        for (float value : values) raw.add(Float.toString(value));
        s.writer.write(id + "," + name + "," + (s.count + 1) + "," + time + "," + (time-start)
                + "," + (now-start) + "," + utc + "," + accuracy + "," + status + "," + raw + "\n");
        if (!status.equals("ok")) s.anomalies++;
        if (status.equals("gap")) s.gaps++;
        if (s.count > 0) {
            if (time < s.previous) s.reversals++;
            if (time == s.previous) s.duplicates++;
            if (time <= s.previous) s.strictlyIncreasing = false;
        }
        if (s.hasCurrent) {
            s.pairs++;
            s.pairedNs += delta;
        }
        if (s.count > 0 || pauseCount > 0) s.maxInterval = Math.max(s.maxInterval, delta);
        s.hasCurrent = true;
        s.beforePause = 0;
        s.maxDelay = Math.max(s.maxDelay, now - time);
        if (now < time) {
            earlyReceipt = true;
            s.earlyReceipts++;
            s.maxEarlyNs = Math.max(s.maxEarlyNs, time - now);
        }
        s.count++;
        samples++;
        s.previous = time;
        s.received = now;
        if (pressure != null && "pressure".equals(name))
            pressure.add(time - start, now - start, status, accuracy, values);
    }

    boolean estimatingHeight() {
        return !finished && !paused() && pressure != null && pressure.available()
                && !streams.get("pressure").resumeFailed;
    }

    HeightChange heightChange(long now) {
        return estimatingHeight() ? pressure.current(now - start) : null;
    }

    long sampleCount() { return samples; }

    String markerSession(long pressed) {
        if (finished || paused() || pressed < resumedAt) throw new IllegalStateException("Not recording");
        return id;
    }
    boolean clockWarning() { return sensorClockMismatch || clockShifts != 0; }
    boolean earlyReceipt() { return earlyReceipt; }
    boolean outsideSession() { return outsideSession; }

    // Allow time for the first callbacks after registration, independent of the recording timeline.
    void sensorsReady(long now) { registeredAt = now; }

    private boolean waiting(long now) {
        return now - Math.max(resumedAt, registeredAt) <= RECEIPT_WINDOW_NS;
    }

    boolean receiving(String name, long now) {
        Stream s = streams.get(name);
        return s != null && s.hasCurrent && now - s.received <= RECEIPT_WINDOW_NS;
    }

    MotionReception reception(long now) {
        if (paused() || finished) return new MotionReception();
        int expected = 0, recent = 0;
        for (Map.Entry<String, Stream> entry : streams.entrySet()) {
            if (entry.getValue().resumeFailed) continue;
            expected++;
            if (receiving(entry.getKey(), now)) recent++;
        }
        MotionReception.State state = expected > 0 && recent == expected ? MotionReception.State.ALL
                : waiting(now) ? MotionReception.State.WAITING
                : recent == 0 ? MotionReception.State.NONE : MotionReception.State.PARTIAL;
        return new MotionReception(state, registrationFailed, expected < streams.size());
    }

    void checkpoint(long now) throws IOException {
        if (now - flushed >= 1_000_000_000L) {
            for (Stream s : streams.values()) s.writer.flush();
            flushed = now;
        }
    }

    String state(String name, long now) {
        Stream s = streams.get(name);
        if (s == null) return "取得・登録失敗";
        if (!finished && paused()) return "一時停止中 ・ " + s.count + " 件";
        if (s.resumeFailed) return "再開失敗 ・ " + s.count + " 件";
        if (!finished && !s.hasCurrent && waiting(now)) return "受信待ち · " + s.count;
        if (s.count == 0 || (!finished && !receiving(name, now))) return "受信なし · " + s.count;
        if (s.outsideSession || s.pauseConflict) return s.count + " 件 ・ 時刻要確認";
        if (s.anomalies > 0) return s.count + " 件 ・要確認 " + s.anomalies;
        if (s.earlyReceipts > 0) return s.count + " 件 ・ 受信先行";
        Double measured = s.measuredHz();
        return s.count + " 件" + (measured == null ? "" : String.format(Locale.ROOT, "  %.1f Hz", measured));
    }

    void finish(String reason, long now, Instant utc) throws IOException {
        finish(reason, now, utc, null);
    }

    void finish(String reason, long now, Instant utc, StopSource source) throws IOException {
        finished = true;
        IOException error = null;
        StringJoiner quality = new StringJoiner(",", "{", "}");
        for (Map.Entry<String, Stream> entry : streams.entrySet()) {
            Stream s = entry.getValue();
            try { s.writer.close(); } catch (IOException e) { error = e; }
            // Check all observed times, even if a later row reversed back inside the window.
            if (s.latestEvent > now) s.outsideSession = true;
            if (s.outsideSession) outsideSession = true;
            Double hz = s.measuredHz();
            if (pauseCount > 0 && !s.hasCurrent && (!paused() || s.beforePause > GAP_NS))
                s.pauseWarning = true;
            // A measurement already included in these totals may belong to a later
            // pause. Keep its native row, but do not call the paused time a dropout.
            quality.add("\"" + entry.getKey() + "\":{\"count\":" + s.count
                    + (s.initial == null ? "" : ",\"initial_sensor\":" + s.initial.json())
                    + ",\"measured_hz\":" + hz + ",\"anomalies\":" + s.anomalies
                    + ",\"outside_session\":" + s.outsideSession
                    + ",\"resume_failures\":" + s.resumeFailures
                    + ",\"pause_coverage_warning\":" + s.pauseWarning
                    + ",\"gaps\":" + (s.pauseConflict ? "null" : s.gaps) + ",\"early_receipts\":" + s.earlyReceipts
                    + ",\"reversals\":" + s.reversals + ",\"duplicates\":" + s.duplicates
                    + ",\"max_early_ns\":" + (s.earlyReceipts > 0 ? s.maxEarlyNs : "null")
                    + ",\"max_interval_ns\":" + (!s.pauseConflict && s.maxInterval != Long.MIN_VALUE ? s.maxInterval : "null")
                    + ",\"max_delay_ns\":" + (s.count > 0 ? s.maxDelay : "null") + "}");
        }
        if (error != null) throw error;
        observeClock(now, utc);
        write("recording-quality.json", quality.toString());
        String terminal = "low_storage".equals(reason)
                ? "\"reason\":\"interrupted\",\"stop_detail\":\"low_storage\""
                : "\"reason\":\"" + reason + "\"";
        if ("stopped".equals(reason) && source != null)
            terminal += ",\"stop_source\":\"" + source.getCode() + "\"";
        write("end.json", "{" + terminal + ",\"elapsed_ns\":\"" + (now-start)
                + "\",\"end_utc\":\"" + utc + "\",\"samples\":" + samples
                + ",\"rate_changes\":" + rateChanges + ",\"final_requested_hz\":" + currentRate.getHz()
                + ",\"pause_count\":" + pauseCount + ",\"paused_ns\":\""
                + (pausedNs + (paused() ? now - pauseStart : 0)) + "\""
                + ",\"clock_shifts\":" + clockShifts
                + ",\"sensor_clock_mismatch\":" + sensorClockMismatch + "}");
    }

    static void export(Path dir, OutputStream out) throws IOException {
        MotionArchive.write(dir, out);
    }
}
