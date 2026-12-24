package org.pianojockl.komponist.data

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.UUID

data class Project(
    val id: String,
    val name: String,
    val main: String,
    val updatedAt: Long,
)

/** Local projects stored as ordinary LilyPond files in the app's files dir. */
class ProjectStore(private val root: File) {
    constructor(context: Context) : this(File(context.filesDir, "projects"))

    private val metaName = "project.json"

    fun list(): List<Project> {
        root.mkdirs()
        return root.listFiles().orEmpty()
            .filter { it.isDirectory && !it.name.startsWith(".") }
            .mapNotNull { readMeta(it) }
            .sortedByDescending { it.updatedAt }
    }

    fun create(name: String): Project {
        val id = UUID.randomUUID().toString()
        val dir = projectDir(id)
        if (!dir.mkdirs()) throw IOException("Could not create the project directory.")
        val project = Project(
            id = id,
            name = sanitizeName(name),
            main = "main.ly",
            updatedAt = System.currentTimeMillis(),
        )
        writeText(dir, "main.ly", DEFAULT_SCORE)
        writeMeta(project)
        return project
    }

    fun createFromLy(displayName: String, content: String): Project {
        val id = UUID.randomUUID().toString()
        val dir = projectDir(id)
        if (!dir.mkdirs()) throw IOException("Could not create the project directory.")
        try {
            val main = safeLyFileName(displayName)
            val name = displayName.substringBeforeLast('.').ifBlank { "Untitled" }
            val project = Project(
                id = id,
                name = sanitizeName(name),
                main = main,
                updatedAt = System.currentTimeMillis(),
            )
            writeText(dir, main, content)
            writeMeta(project)
            return project
        } catch (exc: Exception) {
            dir.deleteRecursively()
            throw exc
        }
    }

    fun createFromZip(displayName: String, input: InputStream): Project {
        root.mkdirs()
        val id = UUID.randomUUID().toString()
        val staging = File(root, ".import-$id")
        val dir = projectDir(id)
        try {
            SafeZip.extract(input, staging)
            File(staging, metaName).delete()
            val files = staging.walkTopDown()
                .filter { it.isFile }
                .sortedWith(
                    compareBy<File> { it.relativeTo(staging).path.count { ch -> ch == '/' } }
                        .thenBy { it.relativeTo(staging).invariantSeparatorsPath },
                )
                .toList()
            val mainFile = File(staging, "main.ly").takeIf { it.isFile }
                ?: files.firstOrNull { it.name.endsWith(".ly") }
                ?: throw IOException("The archive contains no .ly files.")
            val main = mainFile.relativeTo(staging).invariantSeparatorsPath
            val name = displayName.substringBeforeLast('.').ifBlank { "Untitled" }
            if (!staging.renameTo(dir)) {
                staging.copyRecursively(dir, overwrite = true)
                staging.deleteRecursively()
            }
            val project = Project(
                id = id,
                name = sanitizeName(name),
                main = main,
                updatedAt = System.currentTimeMillis(),
            )
            writeMeta(project)
            return project
        } catch (exc: Exception) {
            staging.deleteRecursively()
            dir.deleteRecursively()
            throw exc
        }
    }

    fun delete(id: String) {
        projectDir(id).deleteRecursively()
    }

    fun mainFile(id: String): String {
        val dir = projectDir(id)
        return readMeta(dir)?.main ?: "main.ly"
    }

    fun files(id: String): List<String> {
        val dir = projectDir(id)
        if (!dir.isDirectory) return emptyList()
        return dir.walkTopDown()
            .filter { it.isFile && !it.name.startsWith(".") && it.name != metaName }
            .map { it.relativeTo(dir).invariantSeparatorsPath }
            .sortedWith(compareBy<String> { it.count { ch -> ch == '/' } }.thenBy { it })
            .toList()
    }

    fun readText(id: String, relative: String): String {
        val target = resolveFile(id, relative)
        return target.readText(Charsets.UTF_8)
    }

    fun writeText(id: String, relative: String, text: String) {
        if (relative == metaName) throw IOException("That file is reserved.")
        val target = resolveFile(id, relative)
        val dir = projectDir(id)
        val project = readMeta(dir) ?: throw IOException("Project not found.")
        target.parentFile?.let { parent ->
            if (!parent.exists() && !parent.mkdirs()) {
                throw IOException("Could not create the directory.")
            }
        }
        val temp = File(target.parentFile, ".${target.name}.tmp")
        try {
            temp.writeText(text, Charsets.UTF_8)
            try {
                Files.move(
                    temp.toPath(),
                    target.toPath(),
                    StandardCopyOption.REPLACE_EXISTING,
                    StandardCopyOption.ATOMIC_MOVE,
                )
            } catch (_: java.nio.file.AtomicMoveNotSupportedException) {
                Files.move(
                    temp.toPath(),
                    target.toPath(),
                    StandardCopyOption.REPLACE_EXISTING,
                )
            }
        } finally {
            temp.delete()
        }
        writeMeta(project.copy(updatedAt = System.currentTimeMillis()))
    }

    fun zipProject(id: String, output: File) {
        val dir = projectDir(id)
        if (!dir.isDirectory) throw IOException("Project not found.")
        SafeZip.zipDirectory(dir, output, skipNames = setOf(metaName))
    }

    private fun resolveFile(id: String, relative: String): File {
        val name = SafeZip.normalizeEntry(relative)
        val dir = projectDir(id).canonicalFile
        val target = File(dir, name).canonicalFile
        if (target != dir && !target.path.startsWith(dir.path + File.separator)) {
            throw IOException("Path escapes the project directory.")
        }
        return target
    }

    private fun projectDir(id: String): File {
        if (!SAFE_ID.matches(id)) throw IOException("Invalid project id.")
        return File(root, id)
    }

    private fun writeText(dir: File, relative: String, text: String) {
        val target = File(dir, relative)
        target.parentFile?.mkdirs()
        target.writeText(text, Charsets.UTF_8)
    }

    private fun writeMeta(project: Project) {
        val dir = projectDir(project.id)
        val json = JSONObject()
            .put("id", project.id)
            .put("name", project.name)
            .put("main", project.main)
            .put("updatedAt", project.updatedAt)
        val temp = File(dir, ".$metaName.tmp")
        temp.writeText(json.toString(), Charsets.UTF_8)
        try {
            Files.move(
                temp.toPath(),
                File(dir, metaName).toPath(),
                StandardCopyOption.REPLACE_EXISTING,
                StandardCopyOption.ATOMIC_MOVE,
            )
        } catch (_: java.nio.file.AtomicMoveNotSupportedException) {
            Files.move(
                temp.toPath(),
                File(dir, metaName).toPath(),
                StandardCopyOption.REPLACE_EXISTING,
            )
        } finally {
            temp.delete()
        }
    }

    private fun readMeta(dir: File): Project? {
        val file = File(dir, metaName)
        if (!file.isFile) return null
        return try {
            val json = JSONObject(file.readText(Charsets.UTF_8))
            val id = json.optString("id", dir.name)
            if (!SAFE_ID.matches(id)) return null
            Project(
                id = id,
                name = json.optString("name", "Untitled").ifBlank { "Untitled" },
                main = json.optString("main", "main.ly").ifBlank { "main.ly" },
                updatedAt = json.optLong("updatedAt", 0L),
            )
        } catch (_: Exception) {
            null
        }
    }

    companion object {
        private val SAFE_ID = Regex("[0-9a-f-]{8,64}")
        private val DEFAULT_SCORE = """
            \version "2.26.0"

            \header { title = "Untitled" }

            \score {
              \new Staff { c'1 }
              \layout { }
            }
        """.trimIndent() + "\n"

        fun sanitizeName(raw: String): String {
            val cleaned = raw.trim()
                .replace(Regex("[\\r\\n\\t]+"), " ")
                .replace(Regex("\\s+"), " ")
                .take(80)
            return cleaned.ifBlank { "Untitled" }
        }

        fun safeLyFileName(raw: String): String {
            val base = raw.substringAfterLast('/').substringAfterLast('\\')
                .replace(Regex("[^A-Za-z0-9._-]"), "_")
                .trim()
                .take(120)
            if (base.isBlank() || base.all { it == '.' } || base.equals(".ly", ignoreCase = true)) {
                return "score.ly"
            }
            val cleaned = base.trimStart('.').trim()
            if (cleaned.isBlank()) return "score.ly"
            return if (cleaned.endsWith(".ly")) cleaned else "$cleaned.ly"
        }
    }
}
