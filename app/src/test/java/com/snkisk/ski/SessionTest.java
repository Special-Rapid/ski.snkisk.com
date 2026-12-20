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
        session = new Session(tmp.getRoot().toPath(), base, Instant.EPOCH);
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
        session.finish("interrupted");
        Map<String,String> files = archive();
        String csv = files.get("gravity.csv");
        assertTrue(csv.contains(",1,9900000000000002,1,8,"));
        assertTrue(csv.contains(",duplicate,1.0 -2.0 3.0"));
        assertTrue(csv.contains(",reversed,"));
        assertTrue(csv.contains(",gap,"));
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
        session.finish("stopped");
    }

    @Test public void exportCanRetryAfterFailure() throws IOException {
        start();
        session.finish("stopped");
        assertThrows(IOException.class, () -> Session.export(session.dir, new OutputStream() {
            public void write(int b) throws IOException { throw new IOException("full"); }
        }));
        assertTrue(archive().get("end.json").contains("stopped"));
    }

    @Test public void rejectsEmptyRegistration() {
        assertThrows(IOException.class, () -> session.configure(Map.of("pressure","failed")));
    }
}
