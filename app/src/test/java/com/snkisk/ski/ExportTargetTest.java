package com.snkisk.ski;

import org.junit.Test;
import static org.junit.Assert.*;

public class ExportTargetTest {
    @Test public void acceptsOnlyWritableContentDocuments() {
        assertTrue(ExportTarget.accepts("content", "example.documents", true, true));
        assertFalse(ExportTarget.accepts("content", "example.documents", false, true));
        assertFalse(ExportTarget.accepts("content", "example.documents", true, false));
        assertFalse(ExportTarget.accepts("content", "", true, true));
        assertFalse(ExportTarget.accepts("content", null, true, true));
    }

    @Test public void rejectsNonContentDestinationsEvenWithAGrant() {
        for (String scheme : new String[]{"file", "android.resource", "https", "", null}) {
            assertFalse(ExportTarget.accepts(scheme, "example.documents", true, true));
        }
    }
}
