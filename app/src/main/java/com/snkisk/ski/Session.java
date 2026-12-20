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

    private static final class Stream {
        BufferedWriter writer;
        long count, previous, received, anomalies;
        Stream(BufferedWriter writer) { this.writer = writer; }
    }

    Session(Path root, long start, Instant utc) throws IOException {
        this.start = flushed = start;
        dir = Files.createDirectory(root.resolve("ski-session-" + id));
        write("metadata.json", "{\"schema\":1,\"session_id\":\"" + id
                + "\",\"source\":\"Android SensorEvent\",\"clock\":\"elapsedRealtimeNanos\","
                + "\"start_ns\":\"" + start + "\",\"start_utc\":\"" + utc + "\"}");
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
        String status = time < start ? "before_start" : s.count == 0 ? "ok"
                : time < s.previous ? "reversed" : time == s.previous ? "duplicate"
                : time - s.previous > 250_000_000L ? "gap" : "ok";
        if (!status.equals("ok")) s.anomalies++;
        StringJoiner raw = new StringJoiner(" ");
        for (float value : values) raw.add(Float.toString(value));
        s.writer.write(id + "," + name + "," + (++s.count) + "," + time + "," + (time-start)
                + "," + (now-start) + "," + utc + "," + accuracy + "," + status + "," + raw + "\n");
        s.previous = time;
        s.received = now;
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
        if (s.count == 0 || now - s.received > 2_000_000_000L) return "受信なし · " + s.count;
        return s.count + " 件" + (s.anomalies == 0 ? "" : " ⚠ " + s.anomalies);
    }

    void finish(String reason) throws IOException {
        IOException error = null;
        for (Stream s : streams.values()) {
            try { s.writer.close(); } catch (IOException e) { error = e; }
        }
        if (error != null) throw error;
        write("end.json", "{\"reason\":\"" + reason + "\"}");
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
