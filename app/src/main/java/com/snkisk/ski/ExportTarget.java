package com.snkisk.ski;

/** Only accept a writable document from the system file picker. */
final class ExportTarget {
    private ExportTarget() {}

    static boolean accepts(String scheme, String authority, boolean document, boolean writeGrant) {
        return "content".equals(scheme) && authority != null && !authority.trim().isEmpty()
                && document && writeGrant;
    }
}
