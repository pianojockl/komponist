package org.pianojockl.komponist.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

class SafeZipTest {
    private fun zip(vararg entries: Pair<String, String>): ByteArray {
        val buffer = ByteArrayOutputStream()
        ZipOutputStream(buffer).use { zip ->
            entries.forEach { (name, content) ->
                zip.putNextEntry(ZipEntry(name))
                zip.write(content.toByteArray())
                zip.closeEntry()
            }
        }
        return buffer.toByteArray()
    }

    @Test
    fun extractsNestedFiles() {
        val destination = Files.createTempDirectory("komponist-test").toFile()
        try {
            val bytes = zip("main.ly" to "\\version", "parts/vocal.ily" to "vocal = { c1 }")
            SafeZip.extract(ByteArrayInputStream(bytes), destination)
            assertEquals("\\version", File(destination, "main.ly").readText())
            assertEquals("vocal = { c1 }", File(destination, "parts/vocal.ily").readText())
        } finally {
            destination.deleteRecursively()
        }
    }

    @Test
    fun rejectsTraversalAndHiddenPaths() {
        val destination = Files.createTempDirectory("komponist-test").toFile()
        try {
            for (name in listOf("../evil.ly", "/absolute.ly", ".hidden", "a/../../b.ly")) {
                val bytes = zip(name to "x")
                assertThrows(IOException::class.java) {
                    SafeZip.extract(ByteArrayInputStream(bytes), destination)
                }
            }
        } finally {
            destination.deleteRecursively()
        }
    }

    @Test
    fun rejectsDuplicatesCountAndSize() {
        val destination = Files.createTempDirectory("komponist-test").toFile()
        try {
            val duplicate = zip("same.ly" to "x", "./same.ly" to "y")
            assertThrows(IOException::class.java) {
                SafeZip.extract(ByteArrayInputStream(duplicate), destination)
            }
            assertThrows(IOException::class.java) {
                SafeZip.extract(ByteArrayInputStream(zip("a.ly" to "x", "b.ly" to "y")), destination, maxFiles = 1)
            }
            assertThrows(IOException::class.java) {
                SafeZip.extract(ByteArrayInputStream(zip("a.ly" to "12345")), destination, maxBytes = 4)
            }
        } finally {
            destination.deleteRecursively()
        }
    }

    @Test
    fun zipDirectorySkipsMetadataAndRoundTrips() {
        val source = Files.createTempDirectory("komponist-test").toFile()
        val output = File.createTempFile("komponist-test", ".zip")
        try {
            File(source, "main.ly").writeText("main")
            File(source, "project.json").writeText("{}")
            File(source, "parts").mkdirs()
            File(source, "parts/inc.ily").writeText("inc")
            SafeZip.zipDirectory(source, output, skipNames = setOf("project.json"))
            val roundTrip = Files.createTempDirectory("komponist-test").toFile()
            try {
                SafeZip.extract(output.inputStream(), roundTrip)
                assertEquals("main", File(roundTrip, "main.ly").readText())
                assertEquals("inc", File(roundTrip, "parts/inc.ily").readText())
                assertFalse(File(roundTrip, "project.json").exists())
                assertTrue(File(roundTrip, "parts").isDirectory)
            } finally {
                roundTrip.deleteRecursively()
            }
        } finally {
            source.deleteRecursively()
            output.delete()
        }
    }
}
