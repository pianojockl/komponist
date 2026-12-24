package org.pianojockl.komponist.data

import android.content.Context
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

private val Context.settingsDataStore by preferencesDataStore(name = "settings")

data class ServerConfig(
    val url: String = "",
    val token: String = "",
) {
    val isConfigured: Boolean
        get() = url.isNotBlank() && token.isNotBlank()
}

class SettingsRepository(private val context: Context) {
    private val urlKey = stringPreferencesKey("server_url")
    private val tokenKey = stringPreferencesKey("server_token")

    val config: Flow<ServerConfig> = context.settingsDataStore.data.map { prefs ->
        val token = prefs[tokenKey]?.let { encrypted ->
            runCatching { CredentialCipher.decrypt(encrypted) }.getOrDefault("")
        }.orEmpty()
        ServerConfig(
            url = prefs[urlKey].orEmpty(),
            token = token,
        )
    }

    suspend fun save(config: ServerConfig) {
        val url = config.url.trim().trimEnd('/')
        val token = config.token.trim()
        context.settingsDataStore.edit { prefs ->
            prefs[urlKey] = url
            if (token.isBlank()) {
                prefs.remove(tokenKey)
            } else {
                prefs[tokenKey] = CredentialCipher.encrypt(token)
            }
        }
    }
}

/** Pure validation kept here so the settings UI and tests share one rule. */
object ServerUrl {
    fun validate(raw: String): String? {
        val url = raw.trim()
        if (url.isEmpty()) return "Enter the server URL."
        if (!url.startsWith("https://", ignoreCase = true)) {
            return "Use an https:// URL. The token must not cross the network in clear text."
        }
        if (url.length > 2048 || url.any { it.isWhitespace() }) {
            return "The server URL is not valid."
        }
        val uri = runCatching { java.net.URI(url) }.getOrNull()
        if (uri == null || uri.scheme?.lowercase() != "https" || uri.host.isNullOrBlank()) {
            return "The server URL is not valid."
        }
        return null
    }
}
