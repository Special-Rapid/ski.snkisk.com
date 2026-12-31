package com.snkisk.ski;

import org.junit.*;
import org.junit.rules.TemporaryFolder;
import java.io.*;
import java.nio.file.*;
import static java.nio.charset.StandardCharsets.UTF_8;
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

    private void measured(long ms) throws IOException {
        session.sample("gravity", base + ms * 1_000_000L, base + ms * 1_000_000L,
                Instant.EPOCH.plusMillis(ms), 3, new float[]{1, 2, 3});
    }

    @Test public void archiveIdentifiesTheRecordingBuildWithoutRelabelingOlderFiles() throws IOException, org.json.JSONException {
        start();
        measured(0);
        session.finish("stopped", base + 20_000_000L, Instant.EPOCH.plusMillis(20));
        Path file = session.dir.resolve("metadata.json");
        String original = new String(Files.readAllBytes(file), UTF_8);
        assertEquals(original, archive().get("metadata.json"));
        org.json.JSONObject meta = new org.json.JSONObject(original);
        assertEquals(1, meta.getInt("schema"));
        assertEquals(BuildConfig.VERSION_NAME, meta.get("app_version"));
        assertEquals(BuildConfig.VERSION_CODE, meta.get("app_build"));
        assertTrue(BuildConfig.VERSION_NAME.matches("(0|[1-9][0-9]*)(\\.(0|[1-9][0-9]*)){2}"));
        assertTrue(BuildConfig.VERSION_CODE > 0 && BuildConfig.VERSION_CODE <= 2_100_000_000);

        meta.remove("app_version");
        meta.remove("app_build");
        String oldMetadata = meta.toString();
        Files.write(file, oldMetadata.getBytes(UTF_8));
        assertEquals(oldMetadata, archive().get("metadata.json"));
        assertEquals(oldMetadata, new String(Files.readAllBytes(file), UTF_8));
    }

    @Test public void rateMarkersRecordOnlySuccessfulChangesWithoutAlteringOriginalProfile() throws IOException {
        start();
        measured(0);
        measured(20);
        session.pause(base + 40_000_000L);
        session.resume(base + 70_000_000L, Rate.ECONOMY, name -> true);
        measured(80);
        measured(120);
        session.pause(base + 140_000_000L);
        session.resume(base + 170_000_000L, Rate.ECONOMY, name -> true);
        measured(180);
        session.finish("stopped", base + 220_000_000L, Instant.EPOCH.plusMillis(220));
        Map<String,String> files = archive();
        String events = files.get("events.csv");
        assertTrue(events.contains("70000000,resume\n70000000,rate_25hz\n"));
        assertEquals(1, events.lines().filter(line -> line.contains("rate_")).count());
        assertTrue(files.get("metadata.json").contains("\"requested_hz\":50"));
        assertTrue(files.get("end.json").contains("\"rate_changes\":1,\"final_requested_hz\":25"));
        assertTrue(files.get("recording-quality.json").contains("\"measured_hz\":33.333"));
    }

    @Test public void pausePreservesNativeTimingSequenceAndRateAcrossSegments() throws IOException {
        start();
        measured(0);
        measured(100);
        session.pause(base + 200_000_000L);
        assertTrue(session.paused());
        assertFalse(session.receiving("gravity", base + 200_000_000L));
        measured(201);
        assertEquals(2, session.sampleCount());
        session.resume(base + 900_000_000L, Rate.STANDARD, name -> true);
        assertFalse(session.receiving("gravity", base + 901_000_000L));
        session.sample("gravity", base + 850_000_000L, base + 901_000_000L, Instant.EPOCH.plusMillis(901),
                3, new float[]{0, 0, 0});
        measured(900);
        measured(1000);
        session.finish("stopped", base + 1_100_000_000L, Instant.EPOCH.plusMillis(1100));
        Map<String,String> files = archive();
        assertTrue(files.get("events.csv").endsWith("200000000,pause\n900000000,resume\n"));
        assertTrue(files.get("end.json").contains("\"pause_count\":1,\"paused_ns\":\"700000000\""));
        assertTrue(files.get("gravity.csv").contains(",3," + (base + 900_000_000L) + ",900000000,"));
        assertEquals(5, files.get("gravity.csv").lines().count());
        String data = files.get("recording-quality.json");
        assertTrue(data.contains("\"measured_hz\":10.0,"));
        assertTrue(data.contains("\"max_interval_ns\":100000000,"));
        assertTrue(data.contains("\"gaps\":0,"));
        assertTrue(data.contains("\"pause_coverage_warning\":false,"));
    }

    @Test public void failedLookupDoesNotCreateAnEmptyChannelOrHideOtherSensors() throws IOException {
        session.configure(Map.of("gravity", "active", "gyroscope", "failed", "pressure", "unsupported"));
        measured(10);
        assertEquals("取得・登録失敗", session.state("gyroscope", base + 11_000_000L));
        session.finish("stopped", base + 20_000_000L, Instant.EPOCH.plusMillis(20));
        Map<String,String> files = archive();
        assertTrue(files.get("sensor-capabilities.json").contains("\"gyroscope\":\"failed\""));
        assertTrue(files.get("sensor-capabilities.json").contains("\"pressure\":\"unsupported\""));
        assertFalse(files.containsKey("gyroscope.csv"));
        assertFalse(files.containsKey("pressure.csv"));
        assertEquals(2, files.get("gravity.csv").lines().count());
    }

    @Test public void noMotionChannelCannotStartAnAuxiliaryOnlyRecording() throws IOException {
        assertThrows(IOException.class, () ->
                session.configure(Map.of("gyroscope", "failed", "pressure", "unsupported")));
        session.finish("error", base + 1, Instant.EPOCH);
        assertTrue(archive().get("end.json").contains("\"reason\":\"error\""));
    }

    @Test public void registrationFailureIsLocalToOneStreamAndTheNextResumeRetriesIt() throws IOException {
        session.configure(Map.of("gravity", "active", "gyroscope", "active", "pressure", "unsupported"));
        measured(10);
        session.pause(base + 20_000_000L);
        session.event(base + 21_000_000L, "screen_off");
        session.event(base + 50_000_000L, "screen_on");
        session.resume(base + 50_000_000L, Rate.HIGH, "gyroscope"::equals);
        measured(60);
        assertTrue(session.state("gravity", base + 60_000_000L).contains("再開失敗"));
        session.sample("gyroscope", base + 60_000_000L, base + 60_000_000L, Instant.EPOCH.plusMillis(60),
                3, new float[]{0, 0, 0});
        assertTrue(session.receiving("gyroscope", base + 60_000_000L));
        assertEquals(2, session.sampleCount());
        session.pause(base + 80_000_000L);
        session.resume(base + 100_000_000L, Rate.STANDARD, name -> true);
        measured(105);
        assertTrue(session.receiving("gravity", base + 105_000_000L));
        session.finish("stopped", base + 120_000_000L, Instant.EPOCH.plusMillis(120));
        Map<String,String> files = archive();
        assertTrue(files.get("events.csv").contains("50000000,screen_on\n50000000,resume\n50000000,resume_failed_gravity\n50000000,rate_100hz\n"));
        assertTrue(files.get("recording-quality.json").contains("\"resume_failures\":1,"));
        assertEquals(3, session.sampleCount());
    }

    @Test public void failureOfAllRegistrationsPreservesTheEarlierRecording() throws IOException {
        start();
        measured(0);
        session.pause(base + 20_000_000L);
        assertThrows(IOException.class, () -> session.resume(base + 50_000_000L, Rate.HIGH, name -> false));
        session.finish("error", base + 60_000_000L, Instant.EPOCH.plusMillis(60));
        Map<String,String> files = archive();
        assertEquals(2, files.get("gravity.csv").lines().count());
        assertTrue(files.get("end.json").contains("\"reason\":\"error\""));
        assertFalse(files.get("events.csv").contains("rate_"));
        assertTrue(files.get("end.json").contains("\"rate_changes\":0,\"final_requested_hz\":50"));
    }

    @Test public void noSamplesBeforePauseDoesNotExtendTheFirstPostResumeGap() throws IOException {
        start();
        session.pause(base + 500_000_000L);
        session.resume(base + 1_000_000_000L, Rate.STANDARD, name -> true);
        measured(1250);
        session.finish("stopped", base + 1_300_000_000L, Instant.EPOCH.plusMillis(1300));
        String data = archive().get("recording-quality.json");
        assertTrue(data.contains("\"measured_hz\":null,"));
        assertTrue(data.contains("\"max_interval_ns\":250000000,"));
        assertTrue(data.contains("\"pause_coverage_warning\":true,"));
        assertTrue(data.contains("\"gaps\":0,"));
    }

    @Test public void longGapBeforePauseAndAfterResumeRemainVisible() throws IOException {
        start();
        measured(0);
        session.pause(base + 251_000_000L);
        session.resume(base + 500_000_000L, Rate.STANDARD, name -> true);
        measured(510);
        session.pause(base + 520_000_000L);
        session.resume(base + 800_000_000L, Rate.STANDARD, name -> true);
        measured(1100);
        session.finish("stopped", base + 1_100_000_000L, Instant.EPOCH.plusMillis(1100));
        String data = archive().get("recording-quality.json");
        assertTrue(data.contains("\"measured_hz\":null,"));
        assertTrue(data.contains("\"max_interval_ns\":300000000,"));
        assertTrue(data.contains("\"gaps\":2,"));
    }

    @Test public void stoppingWhilePausedKeepsAnOpenPauseAndWarnsAboutAnEmptySegment() throws IOException {
        start();
        measured(0);
        session.pause(base + 10_000_000L);
        session.resume(base + 50_000_000L, Rate.STANDARD, name -> true);
        session.pause(base + 150_000_000L);
        assertTrue(session.state("gravity", base + 200_000_000L).contains("一時停止中"));
        session.finish("time_limit", base + 250_000_000L, Instant.EPOCH.plusMillis(250));
        assertEquals("1 件", session.state("gravity", base + 250_000_000L));
        Map<String,String> files = archive();
        assertTrue(files.get("end.json").contains("\"pause_count\":2,\"paused_ns\":\"140000000\""));
        assertTrue(files.get("recording-quality.json").contains("\"pause_coverage_warning\":true,"));
        assertTrue(files.get("events.csv").endsWith("150000000,pause\n"));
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
        assertTrue(session.state("gravity", base).contains("受信待ち"));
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
        session.deviceStatus(base, true, new DeviceStatus(75, false, 512L, ThermalState.NONE, false));
        session.event(base + 1, "screen_off");
        session.deviceStatus(base + 1, false, new DeviceStatus(null, true, null, null, null));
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
        assertEquals("session_elapsed_ns,interactive,battery_percent,power_save,available_mib,thermal_status,power_connected\n"
                + "0,true,75,false,512,none,false\n1,false,,true,,,\n", files.get("device-status.csv"));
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

    @Test public void lowSpaceCannotClaimFinalizationWhenEndMarkerFails() throws IOException {
        start();
        measured(0);
        measured(20);
        Files.createDirectory(session.dir.resolve("end.json.tmp"));
        assertThrows(IOException.class, () ->
                session.finish("low_storage", base + 40_000_000L, Instant.EPOCH.plusMillis(40)));
        assertFalse(Files.exists(session.dir.resolve("end.json")));
        Map<String,String> files = archive();
        assertTrue(files.get("end.json").contains("unclean"));
        assertEquals(3, files.get("gravity.csv").lines().count());
    }

    @Test public void summaryFailureCannotPublishCleanEnd() throws IOException {
        start();
        Files.createDirectory(session.dir.resolve("recording-quality.json.tmp"));
        assertThrows(IOException.class, () -> session.finish("stopped", base, Instant.EPOCH, StopSource.APP));
        assertFalse(Files.exists(session.dir.resolve("end.json")));
        assertTrue(archive().get("end.json").contains("unclean"));
        assertFalse(archive().get("end.json").contains("stop_source"));
    }

    @Test public void earlyReceiptIsDistinctFromClockMismatchAndDoesNotChangeCsv() throws IOException {
        start();
        session.sample("gravity", base + 12_000_000L, base, Instant.EPOCH, 3, new float[]{1});
        assertTrue(session.earlyReceipt());
        assertFalse(session.clockWarning());
        assertFalse(session.outsideSession());
        assertTrue(session.state("gravity", base + 15_000_000L).contains("受信先行"));
        session.finish("stopped", base + 12_000_000L, Instant.EPOCH.plusMillis(12));
        assertFalse(session.outsideSession());
        Map<String,String> files = archive();
        assertTrue(files.get("gravity.csv").contains(",12000000,0,"));
        assertTrue(files.get("recording-quality.json").contains("\"outside_session\":false"));
    }

    @Test public void earlyObservationAtOrAcrossThePauseBoundaryHidesTheRate() throws IOException {
        start();
        measured(0);
        session.sample("gravity", base + 200_000_000L, base + 170_000_000L,
                Instant.EPOCH.plusMillis(170), 3, new float[]{1});
        session.pause(base + 200_000_000L);
        session.resume(base + 900_000_000L, Rate.STANDARD, name -> true);
        measured(960);
        measured(1000);
        session.finish("stopped", base + 1_100_000_000L, Instant.EPOCH.plusMillis(1100));
        String data = archive().get("recording-quality.json");
        assertTrue(data.contains("\"measured_hz\":null,"));
        assertTrue(data.contains("\"outside_session\":false"));
        assertTrue(data.contains("\"pause_coverage_warning\":true"));
        assertTrue(data.contains("\"gaps\":null"));
        assertTrue(data.contains("\"max_interval_ns\":null"));
    }

    @Test public void pauseCannotBeMisreportedAsALongDropout() throws IOException {
        start();
        measured(100);
        session.sample("gravity", base + 450_000_000L, base + 180_000_000L,
                Instant.EPOCH.plusMillis(180), 3, new float[]{1});
        session.pause(base + 200_000_000L);
        session.resume(base + 900_000_000L, Rate.STANDARD, name -> true);
        measured(960);
        session.finish("stopped", base + 1_100_000_000L, Instant.EPOCH.plusMillis(1100));
        String data = archive().get("recording-quality.json");
        assertTrue(data.contains("\"measured_hz\":null"));
        assertTrue(data.contains("\"pause_coverage_warning\":true"));
        assertTrue(data.contains("\"max_interval_ns\":null"));
        assertTrue(data.contains("\"gaps\":null"));
        assertTrue(archive().get("gravity.csv").contains(",450000000,180000000,"));
    }

    @Test public void finalBoundsCheckIncludesEveryMeasurementAndReceipt() throws IOException {
        start();
        session.sample("gravity", base + 27_000_000, base + 1, Instant.EPOCH, 3, new float[]{1});
        session.sample("gravity", base + 3, base + 2, Instant.EPOCH, 3, new float[]{2});
        assertFalse(session.outsideSession());
        session.finish("stopped", base + 20_000_000L, Instant.EPOCH.plusMillis(20));
        assertTrue(session.outsideSession());
        assertTrue(session.state("gravity", base + 20_000_000L).contains("時刻要確認"));
        assertTrue(archive().get("recording-quality.json").contains("\"outside_session\":true"));
        assertEquals(2, session.sampleCount());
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
