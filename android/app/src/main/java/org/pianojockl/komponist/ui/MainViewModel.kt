package org.pianojockl.komponist.ui

import android.app.Application
import android.net.Uri
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.pianojockl.komponist.data.Project
import org.pianojockl.komponist.data.ProjectStore
import org.pianojockl.komponist.data.RenderApiException
import org.pianojockl.komponist.data.RenderClient
import org.pianojockl.komponist.data.ServerConfig
import org.pianojockl.komponist.data.SettingsRepository
import java.io.File
import java.io.IOException
import java.util.UUID

sealed interface RenderState {
    data object Idle : RenderState
    data class Running(val message: String) : RenderState
    data class Failed(val message: String) : RenderState
}

data class OpenProject(
    val project: Project,
    val files: List<String>,
    val selected: String,
    val text: String,
    val dirty: Boolean,
)

data class UiState(
    val projects: List<Project> = emptyList(),
    val config: ServerConfig = ServerConfig(),
    val current: OpenProject? = null,
    val render: RenderState = RenderState.Idle,
    val pdf: File? = null,
    val message: String? = null,
)

class MainViewModel(application: Application) : AndroidViewModel(application) {
    private val store = ProjectStore(application)
    private val settings = SettingsRepository(application)
    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state.asStateFlow()

    init {
        viewModelScope.launch {
            settings.config.collect { config ->
                _state.update { it.copy(config = config) }
            }
        }
        viewModelScope.launch {
            runCatching { withContext(Dispatchers.IO) { store.list() } }
                .onSuccess { projects -> _state.update { it.copy(projects = projects) } }
                .onFailure { error -> showMessage(error) }
        }
    }

    private fun showMessage(error: Throwable) {
        _state.update { it.copy(message = error.message ?: error.javaClass.simpleName) }
    }

    fun dismissMessage() {
        _state.update { it.copy(message = null) }
    }

    fun dismissRenderError() {
        if (_state.value.render is RenderState.Failed) {
            _state.update { it.copy(render = RenderState.Idle) }
        }
    }

    private suspend fun refreshProjects() {
        val projects = withContext(Dispatchers.IO) { store.list() }
        _state.update { it.copy(projects = projects) }
    }

    fun openProject(project: Project) {
        viewModelScope.launch {
            try {
                val files = withContext(Dispatchers.IO) { store.files(project.id) }
                val main = withContext(Dispatchers.IO) { store.mainFile(project.id) }
                val selected = main.takeIf { it in files } ?: files.firstOrNull() ?: main
                val text = withContext(Dispatchers.IO) {
                    runCatching { store.readText(project.id, selected) }.getOrDefault("")
                }
                _state.update {
                    it.copy(
                        current = OpenProject(project, files, selected, text, dirty = false),
                        render = RenderState.Idle,
                        pdf = null,
                        message = null,
                    )
                }
            } catch (exc: CancellationException) {
                throw exc
            } catch (exc: Exception) {
                showMessage(exc)
            }
        }
    }

    fun createProject(name: String) {
        viewModelScope.launch {
            try {
                val project = withContext(Dispatchers.IO) { store.create(name) }
                refreshProjects()
                openProject(project)
            } catch (exc: Exception) {
                showMessage(exc)
            }
        }
    }

    fun importLy(uri: Uri, displayName: String) {
        viewModelScope.launch {
            try {
                val content = withContext(Dispatchers.IO) {
                    getApplication<Application>().contentResolver.openInputStream(uri)
                        ?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }
                        ?: throw IOException("Could not read the selected file.")
                }
                val project = withContext(Dispatchers.IO) {
                    store.createFromLy(displayName, content)
                }
                refreshProjects()
                openProject(project)
            } catch (exc: Exception) {
                showMessage(exc)
            }
        }
    }

    fun importZip(uri: Uri, displayName: String) {
        viewModelScope.launch {
            try {
                val project = withContext(Dispatchers.IO) {
                    val input = getApplication<Application>().contentResolver
                        .openInputStream(uri)
                        ?: throw IOException("Could not read the selected archive.")
                    input.use { store.createFromZip(displayName, it) }
                }
                refreshProjects()
                openProject(project)
            } catch (exc: Exception) {
                showMessage(exc)
            }
        }
    }

    fun selectFile(name: String) {
        val snapshot = _state.value.current ?: return
        if (snapshot.selected == name) return
        viewModelScope.launch {
            try {
                persistCurrent()
                val current = _state.value.current ?: return@launch
                val text = withContext(Dispatchers.IO) {
                    store.readText(current.project.id, name)
                }
                _state.update { state ->
                    val open = state.current ?: return@update state
                    state.copy(current = open.copy(selected = name, text = text, dirty = false))
                }
            } catch (exc: Exception) {
                showMessage(exc)
            }
        }
    }

    fun onTextChange(text: String) {
        _state.update { state ->
            val open = state.current ?: return@update state
            if (open.text == text) state else state.copy(
                current = open.copy(text = text, dirty = true),
            )
        }
    }

    private suspend fun persistCurrent() {
        val snapshot = _state.value.current ?: return
        withContext(Dispatchers.IO) {
            store.writeText(snapshot.project.id, snapshot.selected, snapshot.text)
        }
        _state.update { state ->
            val open = state.current
            if (open != null && open.project.id == snapshot.project.id &&
                open.selected == snapshot.selected && open.text == snapshot.text
            ) {
                state.copy(current = open.copy(dirty = false))
            } else {
                state
            }
        }
    }

    fun save() {
        viewModelScope.launch {
            try {
                persistCurrent()
            } catch (exc: Exception) {
                showMessage(exc)
            }
        }
    }

    fun closeProject() {
        viewModelScope.launch {
            try {
                persistCurrent()
            } catch (exc: Exception) {
                showMessage(exc)
            } finally {
                _state.update {
                    it.copy(
                        current = null,
                        pdf = null,
                        render = RenderState.Idle,
                    )
                }
            }
        }
    }

    fun closePdf() {
        _state.update { it.copy(pdf = null) }
    }

    fun deleteProject(project: Project) {
        viewModelScope.launch {
            try {
                withContext(Dispatchers.IO) { store.delete(project.id) }
                _state.update { state ->
                    val wasOpen = state.current?.project?.id == project.id
                    if (wasOpen) {
                        state.copy(current = null, pdf = null, render = RenderState.Idle)
                    } else {
                        state
                    }
                }
                refreshProjects()
            } catch (exc: Exception) {
                showMessage(exc)
            }
        }
    }

    fun saveConfig(url: String, token: String) {
        val config = ServerConfig(url = url.trim().trimEnd('/'), token = token.trim())
        viewModelScope.launch {
            try {
                settings.save(config)
                _state.update { it.copy(config = config, message = "Settings saved.") }
            } catch (exc: Exception) {
                showMessage(exc)
            }
        }
    }

    fun render() {
        val snapshot = _state.value
        if (snapshot.current == null || snapshot.render is RenderState.Running) return
        if (!snapshot.config.isConfigured) {
            _state.update {
                it.copy(render = RenderState.Failed("Set the server URL and token in Settings first."))
            }
            return
        }
        viewModelScope.launch {
            var bundle: File? = null
            try {
                _state.update { it.copy(render = RenderState.Running("Saving…"), message = null) }
                persistCurrent()
                val current = _state.value.current ?: return@launch
                val config = _state.value.config
                val work = withContext(Dispatchers.IO) {
                    val file = File(
                        getApplication<Application>().cacheDir,
                        "bundle-${UUID.randomUUID()}.zip",
                    )
                    store.zipProject(current.project.id, file)
                    file
                }
                bundle = work
                _state.update { it.copy(render = RenderState.Running("Uploading…")) }
                val client = RenderClient(config.url, config.token)
                var job = client.submit(work, current.project.main)
                val deadline = System.currentTimeMillis() + 300_000L
                while (job.status == "queued" || job.status == "running") {
                    if (System.currentTimeMillis() > deadline) {
                        throw RenderApiException("The render timed out.")
                    }
                    val label = if (job.status == "queued") {
                        "Queued on server…"
                    } else {
                        "Rendering on server…"
                    }
                    _state.update { it.copy(render = RenderState.Running(label)) }
                    delay(800)
                    job = client.job(job.id)
                }
                if (job.status == "error") {
                    throw RenderApiException(
                        job.error ?: job.log ?: "LilyPond could not render the score.",
                    )
                }
                if (job.status != "done") {
                    throw RenderApiException("Unexpected server status: ${job.status}")
                }
                _state.update { it.copy(render = RenderState.Running("Downloading PDF…")) }
                val destination = File(
                    getApplication<Application>().cacheDir,
                    "renders/${job.id}.pdf",
                )
                val pdf = withContext(Dispatchers.IO) {
                    client.downloadPdf(job, destination)
                }
                _state.update { it.copy(render = RenderState.Idle, pdf = pdf) }
            } catch (exc: CancellationException) {
                throw exc
            } catch (exc: Exception) {
                val message = exc.message ?: "Render failed."
                _state.update { it.copy(render = RenderState.Failed(message)) }
            } finally {
                bundle?.delete()
            }
        }
    }
}
