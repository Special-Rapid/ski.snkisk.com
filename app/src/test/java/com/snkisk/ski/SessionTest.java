package com.snkisk.ski;

import org.junit.*;
import org.junit.rules.TemporaryFolder;
import java.io.*;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;
import java.util.zip.*;
import static org.junit.Assert.*;

public class SessionTest {
    @Rule public TemporaryFolder tmp = new TemporaryFolder();
    private Session session;
    private final long base = 9900000000000001L;

    @Before public void setup() throws IOException {
        session = new Session(tmp.getRoot().toPath(), base, Instant.EPOCH, false);
    }

    private void start() throws IOException {
        session.configure(Map.of("gravity", "active", "pressure", "unsupported"));
    }

    private Map<String,String> archive() throws IOException {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        Session.export(session.dir, bytes);
        Map<String,String> result = new HashMap<>();
        try (ZipInputStream zip = new ZipInputStream(new ByteArrayInputStream(bytes.toByteArray()))) {
            ZipEntry entry;
            while ((entry = zip.getNextEntry()) != null)
                result.put(entry.getName(), new String(zip.readAllBytes(), java.nio.charset.StandardCharsets.UTF_8));
        }
        return result;
    }

    @Test public void keepsNativeTimeAndAnomalies() throws IOException {
        start();
        for (long offset : new long[]{1,1,0,300000000})
            session.sample("gravity", base + offset, base + offset + 7, Instant.EPOCH, 3, new float[]{1,-2,3});
        session.finish("interrupted", base + 400000000L, Instant.EPOCH.plusMillis(400));
        Map<String,String> files = archive();
        String csv = files.get("gravity.csv");
        assertTrue(csv.contains(",1,9900000000000002,1,8,"));
        assertTrue(csv.contains(",duplicate,1.0 -2.0 3.0"));
        assertTrue(csv.contains(",reversed,"));
        assertTrue(csv.contains(",gap,"));
        assertTrue(files.get("recording-quality.json").contains("\"measured_hz\":null"));
        assertFalse(files.containsKey("pressure.csv"));
        assertTrue(files.get("end.json").contains("interrupted"));
    }

    @Test public void checkpointSurvivesUncleanExit() throws IOException {
        start();
        assertTrue(session.state("gravity", base).contains("受信なし"));
        session.sample("gravity", base, base, Instant.EPOCH, 0, new float[]{0});
        assertEquals("1 件", session.state("gravity", base));
        session.checkpoint(base + 1000000000L);
        assertTrue(session.state("gravity", base + 3000000000L).contains("受信なし"));
        Map<String,String> files = archive();
        assertTrue(files.get("gravity.csv").contains(",ok,0.0"));
        assertTrue(files.get("end.json").contains("unclean"));
        session.finish("stopped", base + 3000000001L, Instant.EPOCH.plusSeconds(3));
    }

    @Test public void exportCanRetryAfterFailure() throws IOException {
        start();
        session.finish("stopped", base, Instant.EPOCH);
        assertThrows(IOException.class, () -> Session.export(session.dir, new OutputStream() {
            public void write(int b) throws IOException { throw new IOException("full"); }
        }));
        assertTrue(archive().get("end.json").contains("stopped"));
    }

    @Test public void measuresIntervalsSeparatelyFromBatchedDelivery() throws IOException {
        start();
        session.event(base, "screen_on");
        session.deviceStatus(base, true, new DeviceStatus(75, false, 512L, ThermalState.NONE));
        session.event(base + 1, "screen_off");
        session.deviceStatus(base + 1, false, new DeviceStatus(null, true, null, null));
        for (int i = 0; i < 51; i++) {
            session.sample("gravity", base + i * 20_000_000L, base + 1_000_000_000L,
                    Instant.EPOCH, 3, new float[]{0, 0, 9.8f});
        }
        assertTrue(session.receiving("gravity", base + 2_000_000_000L));
        assertFalse(session.receiving("gravity", base + 3_000_000_001L));
        session.finish("time_limit", base + 4_000_000_000L, Instant.EPOCH.plusSeconds(4));
        Map<String,String> files = archive();
        String quality = files.get("recording-quality.json");
        assertTrue(quality.contains("\"measured_hz\":50.0"));
        assertTrue(quality.contains("\"gaps\":0"));
        assertTrue(quality.contains("\"max_delay_ns\":1000000000"));
        assertTrue(quality.contains("\"max_interval_ns\":20000000"));
        assertTrue(files.get("end.json").contains("\"samples\":51"));
        assertTrue(files.get("end.json").contains("time_limit"));
        assertTrue(files.get("events.csv").contains("1,screen_off"));
        assertEquals("session_elapsed_ns,interactive,battery_percent,power_save,available_mib,thermal_status\n"
                + "0,true,75,false,512,none\n1,false,,true,,\n", files.get("device-status.csv"));
    }

    @Test public void noSamplesHaveNoMeasuredRateOrDelay() throws IOException {
        start();
        session.finish("stopped", base, Instant.EPOCH);
        String quality = archive().get("recording-quality.json");
        assertTrue(quality.contains("\"measured_hz\":null"));
        assertTrue(quality.contains("\"max_delay_ns\":null"));
        assertTrue(quality.contains("\"max_interval_ns\":null"));
        assertFalse(quality.contains("pressure"));
    }

    @Test public void summaryFailureCannotPublishCleanEnd() throws IOException {
        start();
        Files.createDirectory(session.dir.resolve("recording-quality.json.tmp"));
        assertThrows(IOException.class, () -> session.finish("stopped", base, Instant.EPOCH));
        assertFalse(Files.exists(session.dir.resolve("end.json")));
        assertTrue(archive().get("end.json").contains("unclean"));
    }

    @Test public void recordsClockStepsWithoutAdjustingNativeTimes() throws IOException {
        start();
        session.sample("gravity", base + 100, base, Instant.EPOCH, 3, new float[]{1});
        assertFalse(session.clockWarning());
        session.sample("gravity", base + 20_000_100L, base + 20_000_000L,
                Instant.EPOCH.plusMillis(5020), 3, new float[]{1});
        assertTrue(session.clockWarning());
        session.finish("stopped", base + 30_000_000L, Instant.EPOCH.plusMillis(30));
        Map<String,String> files = archive();
        assertTrue(files.get("end.json").contains("\"clock_shifts\":2"));
        assertTrue(files.get("time-anchors.csv").contains(",5000\n"));
        assertTrue(files.get("time-anchors.csv").contains(",-5000\n"));
        String quality = files.get("recording-quality.json");
        assertTrue(quality.contains("\"early_receipts\":2"));
        assertTrue(quality.contains("\"max_delay_ns\":-100"));
        assertTrue(quality.contains("\"measured_hz\":50.0"));
    }

    @Test public void warnsOnFutureSensorClockWithoutRewritingNativeTime() throws IOException {
        start();
        session.sample("gravity", base + 10_800_000_000_000L, base, Instant.EPOCH, 3, new float[]{1});
        assertTrue(session.clockWarning());
        session.finish("stopped", base + 20_000_000L, Instant.EPOCH.plusMillis(20));
        Map<String,String> files = archive();
        assertTrue(files.get("gravity.csv").contains(",10800000000000,0,"));
        assertTrue(files.get("gravity.csv").contains(",clock_mismatch,"));
        assertTrue(files.get("end.json").contains("\"sensor_clock_mismatch\":true"));
        assertTrue(files.get("end.json").contains("\"clock_shifts\":0"));
    }

    @Test public void detectsCorrectionBetweenLastReceiptAndStop() throws IOException {
        start();
        session.sample("gravity", base, base, Instant.EPOCH, 3, new float[]{1});
        assertFalse(session.clockWarning());
        session.finish("stopped", base + 500_000_000L, Instant.EPOCH.plusMillis(3500));
        assertTrue(session.clockWarning());
        assertTrue(archive().get("time-anchors.csv").contains(",3000\n"));
        assertTrue(archive().get("end.json").contains("\"clock_shifts\":1"));
    }

    @Test public void rejectsEmptyRegistration() {
        assertThrows(IOException.class, () -> session.configure(Map.of("pressure","failed")));
    }
}
