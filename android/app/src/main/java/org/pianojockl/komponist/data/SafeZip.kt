package org.pianojockl.komponist.data

import java.io.File
import java.io.IOException
import java.io.InputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

/** Zip handling shared by project import and server-bundle creation. */
object SafeZip {
    const val MAX_FILES = 500
    const val MAX_UNCOMPRESSED_BYTES = 50L * 1024L * 1024L

    fun normalizeEntry(raw: String): String {
        if (raw.isEmpty() || '\u0000' in raw || '\\' in raw) {
            throw IOException("The archive contains an invalid path.")
        }
        if (raw.startsWith("/")) {
            throw IOException("Archive paths must be relative.")
        }
        val parts = raw.split('/').filter { it.isNotEmpty() && it != "." }
        if (parts.isEmpty()) {
            throw IOException("The archive contains an empty path.")
        }
        if (parts.any { it == ".." }) {
            throw IOException("Archive paths must not contain '..'.")
        }
        if (parts.any { it.startsWith(".") }) {
            throw IOException("Archive paths must not contain hidden files.")
        }
        return parts.joinToString("/")
    }

    fun extract(
        input: InputStream,
        destination: File,
        maxFiles: Int = MAX_FILES,
        maxBytes: Long = MAX_UNCOMPRESSED_BYTES,
    ) {
        if (!destination.exists() && !destination.mkdirs()) {
            throw IOException("Could not create the project directory.")
        }
        var files = 0
        var total = 0L
        val seen = HashSet<String>()
        val stream = ZipInputStream(input)
        while (true) {
            val entry: ZipEntry = stream.nextEntry ?: break
            val isDirectory = entry.isDirectory || entry.name.endsWith("/")
            val name = normalizeEntry(entry.name)
            if (!seen.add(name)) {
                throw IOException("The archive contains a duplicate path: $name")
            }
            files += 1
            if (files > maxFiles) {
                throw IOException("The archive has too many files.")
            }
            val target = File(destination, name)
            val root = destination.canonicalFile
            val canonical = target.canonicalFile
            if (canonical != root && !canonical.path.startsWith(root.path + File.separator)) {
                throw IOException("An archive path escapes the project directory.")
            }
            if (isDirectory) {
                canonical.mkdirs()
                stream.closeEntry()
                continue
            }
            canonical.parentFile?.mkdirs()
            canonical.outputStream().use { output ->
                val buffer = ByteArray(64 * 1024)
                while (true) {
                    val read = stream.read(buffer)
                    if (read < 0) break
                    total += read
                    if (total > maxBytes) {
                        throw IOException("The archive is too large.")
                    }
                    output.write(buffer, 0, read)
                }
            }
            stream.closeEntry()
        }
    }

    fun zipDirectory(root: File, output: File, skipNames: Set<String> = emptySet()) {
        val canonicalRoot = root.canonicalFile
        output.parentFile?.mkdirs()
        ZipOutputStream(output.outputStream().buffered()).use { zip ->
            val files = canonicalRoot.walkTopDown()
                .filter { it.isFile && !it.name.startsWith(".") }
                .sortedBy { it.relativeTo(canonicalRoot).path }
            for (file in files) {
                val relative = file.relativeTo(canonicalRoot).invariantSeparatorsPath
                if (file.name in skipNames) continue
                zip.putNextEntry(ZipEntry(relative))
                file.inputStream().use { input -> input.copyTo(zip) }
                zip.closeEntry()
            }
        }
    }
}
