package org.pianojockl.komponist.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.nio.file.Files
import java.nio.file.StandardCopyOption

class RenderApiException(message: String) : Exception(message)

data class RenderJob(
    val id: String,
    val status: String,
    val error: String?,
    val log: String?,
    val pdfUrl: String?,
)

class RenderClient(
    private val baseUrl: String,
    private val token: String,
) {
    suspend fun submit(bundle: File, main: String): RenderJob = withContext(Dispatchers.IO) {
        val encoded = URLEncoder.encode(main, Charsets.UTF_8.name())
        val connection = open("/v1/render?main=$encoded")
        try {
            connection.requestMethod = "POST"
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/zip")
            connection.setRequestProperty("Accept", "application/json")
            connection.setFixedLengthStreamingMode(bundle.length())
            connection.outputStream.use { output ->
                bundle.inputStream().use { input -> input.copyTo(output) }
            }
            val code = connection.responseCode
            val body = readBody(connection, code)
            if (code !in 200..299) throw errorFor(code, body)
            parseJob(body)
        } finally {
            connection.disconnect()
        }
    }

    suspend fun job(id: String): RenderJob = withContext(Dispatchers.IO) {
        val encoded = URLEncoder.encode(id, Charsets.UTF_8.name())
        val connection = open("/v1/jobs/$encoded")
        try {
            connection.requestMethod = "GET"
            connection.setRequestProperty("Accept", "application/json")
            val code = connection.responseCode
            val body = readBody(connection, code)
            if (code !in 200..299) throw errorFor(code, body)
            parseJob(body)
        } finally {
            connection.disconnect()
        }
    }

    suspend fun downloadPdf(job: RenderJob, destination: File): File =
        withContext(Dispatchers.IO) {
            val path = job.pdfUrl
                ?: throw RenderApiException("The server did not return a PDF URL.")
            if (!path.startsWith("/v1/jobs/") || path.contains("..") || path.startsWith("//")) {
                throw RenderApiException("The server returned an unexpected PDF URL.")
            }
            val connection = open(path)
            try {
                connection.requestMethod = "GET"
                connection.setRequestProperty("Accept", "application/pdf")
                connection.readTimeout = 120_000
                val code = connection.responseCode
                if (code !in 200..299) throw errorFor(code, readBody(connection, code))
                destination.parentFile?.mkdirs()
                val temp = File(destination.parentFile, ".${destination.name}.tmp")
                try {
                    connection.inputStream.use { input ->
                        temp.outputStream().use { output -> input.copyTo(output) }
                    }
                    try {
                        Files.move(
                            temp.toPath(),
                            destination.toPath(),
                            StandardCopyOption.REPLACE_EXISTING,
                            StandardCopyOption.ATOMIC_MOVE,
                        )
                    } catch (_: java.nio.file.AtomicMoveNotSupportedException) {
                        Files.move(
                            temp.toPath(),
                            destination.toPath(),
                            StandardCopyOption.REPLACE_EXISTING,
                        )
                    }
                } finally {
                    temp.delete()
                }
                destination
            } finally {
                connection.disconnect()
            }
        }

    private fun open(path: String): HttpURLConnection {
        if (!baseUrl.startsWith("https://", ignoreCase = true)) {
            throw RenderApiException("The server URL must use https://.")
        }
        val connection = URL(baseUrl.trimEnd('/') + path).openConnection() as HttpURLConnection
        connection.connectTimeout = 15_000
        connection.readTimeout = 60_000
        connection.instanceFollowRedirects = false
        connection.setRequestProperty("Authorization", "Bearer $token")
        return connection
    }

    private fun readBody(connection: HttpURLConnection, code: Int): String {
        val stream = if (code in 200..299) connection.inputStream else connection.errorStream
        return stream?.bufferedReader(Charsets.UTF_8)?.use { reader ->
            val builder = StringBuilder()
            val buffer = CharArray(4096)
            while (builder.length < 65_536) {
                val read = reader.read(buffer)
                if (read < 0) break
                builder.append(buffer, 0, read)
            }
            builder.toString()
        }.orEmpty()
    }

    private fun errorFor(code: Int, body: String): RenderApiException {
        val detail = runCatching {
            JSONObject(body).optString("detail").takeIf { it.isNotBlank() }
        }.getOrNull()
        val message = detail ?: body.trim().take(400).ifBlank { "Request failed." }
        val prefix = when (code) {
            401 -> "Authentication failed: check the server token"
            413 -> "Upload too large"
            429 -> "Server busy"
            else -> "Server error ($code)"
        }
        return RenderApiException("$prefix: $message")
    }

    private fun parseJob(body: String): RenderJob {
        val json = try {
            JSONObject(body)
        } catch (_: Exception) {
            throw RenderApiException("The server returned an invalid response.")
        }
        fun nullableString(name: String): String? =
            if (json.isNull(name)) null else json.optString(name).takeIf { it.isNotBlank() }
        val id = json.optString("id")
        val status = json.optString("status")
        if (id.isBlank() || status.isBlank()) {
            throw RenderApiException("The server returned an incomplete job.")
        }
        return RenderJob(
            id = id,
            status = status,
            error = nullableString("error"),
            log = nullableString("log"),
            pdfUrl = nullableString("pdf_url"),
        )
    }
}
