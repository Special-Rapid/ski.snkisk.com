package com.snkisk.ski

import android.content.pm.ServiceInfo
import com.android.aapt.Resources.ResourceTable
import com.android.aapt.Resources.XmlElement
import com.android.aapt.Resources.XmlNode
import java.util.zip.ZipFile
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Check the actual base module after Release manifest and resource merging. */
class ReleaseBundleTest {
    private val bundle = checkNotNull(System.getProperty("ski.releaseBundle"))
    private val manifest = ZipFile(bundle).use { it.xml("manifest/AndroidManifest.xml") }
    private val app = manifest.children("application").single()

    @Test fun recordingPermissionsRemainLimitedToTheOfflineLogger() {
        val expected = setOf(
            "FOREGROUND_SERVICE", "FOREGROUND_SERVICE_HEALTH", "FOREGROUND_SERVICE_LOCATION",
            "HIGH_SAMPLING_RATE_SENSORS", "ACCESS_COARSE_LOCATION", "ACCESS_FINE_LOCATION",
            "POST_NOTIFICATIONS", "WAKE_LOCK"
        ).map { "android.permission.$it" }.toSet()
        val declarations = manifest.childList.map { it.element }.filter { it.name.startsWith("uses-permission") }
        assertEquals(expected, declarations.map { it.android("name").value }.toSet())
        assertEquals(expected.size, declarations.size)
        for (permission in declarations) {
            assertEquals("uses-permission", permission.name)
            assertFalse(permission.attributeList.any { it.name == "maxSdkVersion" })
        }
    }

    @Test fun locationHardwareRemainsOptional() {
        val features = manifest.children("uses-feature")
        for (name in listOf("android.hardware.location", "android.hardware.location.gps",
                            "android.hardware.location.network")) {
            val feature = features.single { it.androidOrNull("name")?.value == name }
            assertFalse(name, feature.flag("required"))
        }
    }

    @Test fun privateRecordingServiceSupportsMotionAndLocation() {
        val service = app.children("service").single {
            it.android("name").value == "com.snkisk.ski.RecordingService"
        }
        for (component in listOf(app, service)) {
            if (component.androidOrNull("enabled") != null) assertTrue(component.flag("enabled"))
        }
        assertFalse(service.flag("exported"))
        assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_HEALTH or ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION,
            service.android("foregroundServiceType").compiledItem.prim.intHexadecimalValue)
    }

    @Test fun backupsAndDeviceTransfersExcludeRecordingFiles() {
        assertFalse(app.flag("allowBackup"))
        assertFalse(app.flag("fullBackupContent"))
        val id = app.android("dataExtractionRules").compiledItem.ref.id
        ZipFile(bundle).use { archive ->
            // Follow the compiled reference. An unused XML file cannot satisfy the test.
            val table = archive.getInputStream(archive.getEntry("base/resources.pb")).use {
                ResourceTable.parseFrom(it)
            }
            val pkg = table.packageList.single { it.packageId.id == id ushr 24 }
            val type = pkg.typeList.single { it.typeId.id == (id ushr 16 and 0xff) }
            assertEquals("xml", type.name)
            val entry = type.entryList.single { it.entryId.id == (id and 0xffff) }
            assertTrue("Expected default extraction rules", entry.configValueList.any { it.config.serializedSize == 0 })
            for (variant in entry.configValueList) {
                val rules = archive.xml(variant.value.item.file.path)
                assertEquals("data-extraction-rules", rules.name)
                for (target in listOf("cloud-backup", "device-transfer")) {
                    val exclusions = rules.children(target).single().children("exclude")
                    val domains = exclusions.filter { it.attribute("path") == "." }.map { it.attribute("domain") }
                    assertTrue(target, domains.containsAll(listOf("root", "file")))
                }
            }
        }
    }

    private fun ZipFile.xml(path: String): XmlElement =
        getInputStream(getEntry("base/$path")).use { XmlNode.parseFrom(it).element }

    private fun XmlElement.children(name: String) =
        childList.map { it.element }.filter { it.name == name && it.namespaceUri.isEmpty() }

    private fun XmlElement.attribute(name: String) =
        attributeList.single { it.name == name && it.namespaceUri.isEmpty() }.value

    private fun XmlElement.androidOrNull(name: String) =
        attributeList.singleOrNull { it.name == name && it.namespaceUri == "http://schemas.android.com/apk/res/android" }

    private fun XmlElement.android(name: String) =
        checkNotNull(androidOrNull(name)) { "Missing android:$name on ${this.name}" }

    private fun XmlElement.flag(name: String): Boolean {
        val value = android(name).compiledItem.prim
        assertTrue(name, value.hasBooleanValue())
        return value.booleanValue
    }
}
