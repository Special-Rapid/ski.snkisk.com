package com.snkisk.ski;

import java.io.*;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;
import java.util.zip.*;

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
    private boolean sensorClockMismatch;

    private static final class Stream {
        BufferedWriter writer;
        long count, first, previous, received, anomalies, gaps, earlyReceipts;
        long reversals, duplicates, maxEarlyNs;
        boolean strictlyIncreasing = true;
        long maxInterval = Long.MIN_VALUE, maxDelay = Long.MIN_VALUE;
        Stream(BufferedWriter writer) { this.writer = writer; }

        Double measuredHz() {
            if (count < 2 || !strictlyIncreasing) return null;
            return (count - 1) * 1e9 / (previous - first);
        }
    }

    Session(Path root, long start, Instant utc, boolean screenOff) throws IOException {
        this(root, start, utc, screenOff, new CaptureProfile());
    }

    Session(Path root, long start, Instant utc, boolean screenOff, CaptureProfile profile) throws IOException {
        this.start = flushed = start;
        dir = Files.createDirectory(root.resolve("ski-session-" + id));
        write("metadata.json", "{\"schema\":1,\"session_id\":\"" + id
                + "\",\"source\":\"Android SensorEvent\",\"clock\":\"elapsedRealtimeNanos\","
                + "\"start_ns\":\"" + start + "\",\"start_utc\":\"" + utc
                + "\",\"screen_off_enabled\":" + screenOff + "," + profile.metadataFields() + "}");
        write("events.csv", "session_elapsed_ns,event\n");
        write("device-status.csv", "session_elapsed_ns,interactive,battery_percent,power_save\n");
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

    void deviceStatus(long now, boolean interactive, int battery, boolean powerSave) throws IOException {
        String percent = battery >= 0 && battery <= 100 ? Integer.toString(battery) : "";
        append("device-status.csv", (now-start) + "," + interactive + "," + percent + "," + powerSave);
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
        StringJoiner json = new StringJoiner(",", "{", "}");
        for (String name : capabilities.keySet()) {
            String state = capabilities.get(name);
            json.add("\"" + name + "\":\"" + state + "\"");
            if (state.equals("active")) {
                BufferedWriter writer = Files.newBufferedWriter(dir.resolve(name + ".csv"));
                streams.put(name, new Stream(writer));
                writer.write(HEADER);
                writer.flush();
            }
        }
        write("sensor-capabilities.json", json.toString());
        if (streams.isEmpty()) throw new IOException("No sensors registered");
    }

    void sample(String name, long time, long now, Instant utc, int accuracy, float[] values)
            throws IOException {
        Stream s = streams.get(name);
        observeClock(now, utc);
        String status = time < start ? "before_start" : s.count == 0 ? "ok"
                : time < s.previous ? "reversed" : time == s.previous ? "duplicate"
                : time - s.previous > 250_000_000L ? "gap" : "ok";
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
        if (s.count == 0) s.first = time;
        else {
            if (time < s.previous) s.reversals++;
            if (time == s.previous) s.duplicates++;
            if (time <= s.previous) s.strictlyIncreasing = false;
            s.maxInterval = Math.max(s.maxInterval, time - s.previous);
        }
        s.maxDelay = Math.max(s.maxDelay, now - time);
        if (now < time) {
            s.earlyReceipts++;
            s.maxEarlyNs = Math.max(s.maxEarlyNs, time - now);
        }
        s.count++;
        samples++;
        s.previous = time;
        s.received = now;
    }

    long sampleCount() { return samples; }
    boolean clockWarning() { return sensorClockMismatch || clockShifts != 0; }

    boolean receiving(String name, long now) {
        Stream s = streams.get(name);
        return s != null && s.count > 0 && now - s.received <= 2_000_000_000L;
    }

    void checkpoint(long now) throws IOException {
        if (now - flushed >= 1_000_000_000L) {
            for (Stream s : streams.values()) s.writer.flush();
            flushed = now;
        }
    }

    String state(String name, long now) {
        Stream s = streams.get(name);
        if (s == null) return "登録失敗";
        if (!receiving(name, now)) return "受信なし · " + s.count;
        if (s.anomalies > 0) return s.count + " 件 ・要確認 " + s.anomalies;
        Double measured = s.measuredHz();
        return s.count + " 件" + (measured == null ? "" : String.format(Locale.ROOT, "  %.1f Hz", measured));
    }

    void finish(String reason, long now, Instant utc) throws IOException {
        IOException error = null;
        StringJoiner quality = new StringJoiner(",", "{", "}");
        for (Map.Entry<String, Stream> entry : streams.entrySet()) {
            Stream s = entry.getValue();
            try { s.writer.close(); } catch (IOException e) { error = e; }
            Double hz = s.measuredHz();
            quality.add("\"" + entry.getKey() + "\":{\"count\":" + s.count
                    + ",\"measured_hz\":" + hz + ",\"anomalies\":" + s.anomalies
                    + ",\"gaps\":" + s.gaps + ",\"early_receipts\":" + s.earlyReceipts
                    + ",\"reversals\":" + s.reversals + ",\"duplicates\":" + s.duplicates
                    + ",\"max_early_ns\":" + (s.earlyReceipts > 0 ? s.maxEarlyNs : "null")
                    + ",\"max_interval_ns\":" + (s.count > 1 ? s.maxInterval : "null")
                    + ",\"max_delay_ns\":" + (s.count > 0 ? s.maxDelay : "null") + "}");
        }
        if (error != null) throw error;
        observeClock(now, utc);
        write("recording-quality.json", quality.toString());
        write("end.json", "{\"reason\":\"" + reason + "\",\"elapsed_ns\":\"" + (now-start)
                + "\",\"end_utc\":\"" + utc + "\",\"samples\":" + samples
                + ",\"clock_shifts\":" + clockShifts
                + ",\"sensor_clock_mismatch\":" + sensorClockMismatch + "}");
    }

    static void export(Path dir, OutputStream out) throws IOException {
        try (ZipOutputStream zip = new ZipOutputStream(out);
             DirectoryStream<Path> files = Files.newDirectoryStream(dir)) {
            for (Path file : files) {
                String name = file.getFileName().toString();
                if (!name.endsWith(".csv") && !name.endsWith(".json")) continue;
                zip.putNextEntry(new ZipEntry(name));
                Files.copy(file, zip);
                zip.closeEntry();
            }
            if (!Files.exists(dir.resolve("end.json"))) {
                zip.putNextEntry(new ZipEntry("end.json"));
                zip.write("{\"reason\":\"unclean\"}".getBytes(java.nio.charset.StandardCharsets.UTF_8));
            }
        }
    }
}
