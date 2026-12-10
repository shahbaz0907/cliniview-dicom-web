package com.gelogiq.mobile

import android.content.Context
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import coil.compose.AsyncImage
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private val DarkBg = Color(0xFF0D1217)
private val SurfaceBg = Color(0xFF151C24)
private val AccentCyan = Color(0xFF00A8E8)
private val MutedText = Color(0xFF8B9BB0)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme(background = DarkBg, surface = SurfaceBg, primary = AccentCyan)) {
                Surface(modifier = Modifier.fillMaxSize(), color = DarkBg) {
                    GeLogiqMobileApp()
                }
            }
        }
    }
}

@Composable
fun GeLogiqMobileApp() {
    val ctx = LocalContext.current
    val prefs = remember { ctx.getSharedPreferences("ge_logiq_prefs", Context.MODE_PRIVATE) }
    val scope = rememberCoroutineScope()

    var serverUrl by remember { mutableStateOf(prefs.getString("server_url", "http://192.168.1.121:8080") ?: "http://192.168.1.121:8080") }
    var loggedIn by remember { mutableStateOf(false) }
    val api = remember { ApiClient(serverUrl) }
    var selectedStudy by remember { mutableStateOf<StudySummary?>(null) }

    if (!loggedIn) {
        LoginScreen(
            initialUrl = serverUrl,
            onLogin = { url, user, pass, onErr ->
                scope.launch {
                    api.baseUrl = url
                    val res = api.login(user, pass)
                    res.onSuccess {
                        serverUrl = url
                        prefs.edit().putString("server_url", url).apply()
                        loggedIn = true
                    }.onFailure {
                        onErr(it.message ?: "Login failed")
                    }
                }
            }
        )
    } else if (selectedStudy == null) {
        WorklistScreen(
            api = api,
            onOpenStudy = { selectedStudy = it },
            onLogout = {
                scope.launch {
                    api.logout()
                    loggedIn = false
                }
            }
        )
    } else {
        ViewerScreen(
            api = api,
            study = selectedStudy!!,
            onBack = { selectedStudy = null }
        )
    }
}

@Composable
fun LoginScreen(
    initialUrl: String,
    onLogin: (String, String, String, (String) -> Unit) -> Unit
) {
    var url by remember { mutableStateOf(initialUrl) }
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var errorMsg by remember { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(false) }

    Column(
        modifier = Modifier.fillMaxSize().padding(24.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Text("GE LOGIQ Totus", fontSize = 26.sp, fontWeight = FontWeight.Bold, color = Color.White)
        Text("Mobile DICOM Viewer (Local Wi-Fi)", fontSize = 14.sp, color = AccentCyan)
        Spacer(Modifier.height(24.dp))

        OutlinedTextField(
            value = url,
            onValueChange = { url = it },
            label = { Text("Local Server URL") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        Spacer(Modifier.height(12.dp))
        OutlinedTextField(
            value = username,
            onValueChange = { username = it },
            label = { Text("Username") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        Spacer(Modifier.height(12.dp))
        OutlinedTextField(
            value = password,
            onValueChange = { password = it },
            label = { Text("Password") },
            visualTransformation = PasswordVisualTransformation(),
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )

        if (errorMsg != null) {
            Spacer(Modifier.height(10.dp))
            Text(errorMsg!!, color = Color(0xFFFF7B72), fontSize = 13.sp)
        }

        Spacer(Modifier.height(20.dp))
        Button(
            onClick = {
                loading = true
                errorMsg = null
                onLogin(url, username, password) { err ->
                    loading = false
                    errorMsg = err
                }
            },
            enabled = !loading,
            modifier = Modifier.fillMaxWidth().height(48.dp)
        ) {
            Text(if (loading) "Signing in..." else "Sign In")
        }
    }
}

@Composable
fun WorklistScreen(
    api: ApiClient,
    onOpenStudy: (StudySummary) -> Unit,
    onLogout: () -> Unit
) {
    val scope = rememberCoroutineScope()
    var search by remember { mutableStateOf("") }
    var studies by remember { mutableStateOf<List<StudySummary>>(emptyList()) }
    var statusMsg by remember { mutableStateOf("Loading studies...") }

    fun refresh() {
        scope.launch {
            api.listStudies(search).onSuccess {
                studies = it
                statusMsg = if (it.isEmpty()) "No studies found." else ""
            }.onFailure {
                statusMsg = "Error: ${it.message}"
            }
        }
    }

    LaunchedEffect(Unit) { refresh() }

    Column(modifier = Modifier.fillMaxSize().padding(14.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text("Ultrasound Worklist", fontSize = 20.sp, fontWeight = FontWeight.Bold, color = Color.White)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TextButton(onClick = { refresh() }) { Text("Refresh") }
                TextButton(onClick = onLogout) { Text("Logout", color = Color(0xFFFF7B72)) }
            }
        }
        Spacer(Modifier.height(8.dp))
        OutlinedTextField(
            value = search,
            onValueChange = { search = it; refresh() },
            label = { Text("Search Patient Name or ID") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        Spacer(Modifier.height(10.dp))
        if (statusMsg.isNotBlank()) {
            Text(statusMsg, color = MutedText, fontSize = 14.sp)
        }
        LazyColumn(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            items(studies) { s ->
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(10.dp))
                        .background(SurfaceBg)
                        .clickable { onOpenStudy(s) }
                        .padding(14.dp)
                ) {
                    Text(s.patientName, fontSize = 16.sp, fontWeight = FontWeight.Bold, color = Color.White)
                    Spacer(Modifier.height(4.dp))
                    Text(
                        "ID: ${s.patientId} • ${s.studyDate} • ${s.modality} (${s.imageCount} img)",
                        fontSize = 13.sp,
                        color = MutedText
                    )
                    if (s.studyDescription.isNotBlank()) {
                        Text(s.studyDescription, fontSize = 13.sp, color = AccentCyan)
                    }
                }
            }
        }
    }
}

@Composable
fun ViewerScreen(
    api: ApiClient,
    study: StudySummary,
    onBack: () -> Unit
) {
    val scope = rememberCoroutineScope()
    var instances by remember { mutableStateOf<List<DicomInstance>>(emptyList()) }
    var selected by remember { mutableStateOf<DicomInstance?>(null) }
    var frameIdx by remember { mutableIntStateOf(0) }
    var playing by remember { mutableStateOf(false) }

    var zoom by remember { mutableFloatStateOf(1f) }
    var offsetX by remember { mutableFloatStateOf(0f) }
    var offsetY by remember { mutableFloatStateOf(0f) }

    LaunchedEffect(study.studyUid) {
        scope.launch {
            api.getStudyInstances(study.studyUid).onSuccess {
                instances = it
                selected = it.firstOrNull()
            }
        }
    }

    LaunchedEffect(playing, selected) {
        val inst = selected ?: return@LaunchedEffect
        if (playing && inst.numberOfFrames > 1) {
            while (playing) {
                delay(120)
                frameIdx = (frameIdx + 1) % inst.numberOfFrames
            }
        }
    }

    Column(modifier = Modifier.fillMaxSize().background(Color.Black)) {
        Row(
            modifier = Modifier.fillMaxWidth().background(SurfaceBg).padding(horizontal = 10.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            TextButton(onClick = onBack) { Text("← Back") }
            Text(study.patientName, color = Color.White, fontWeight = FontWeight.Bold, fontSize = 15.sp)
            TextButton(onClick = { zoom = 1f; offsetX = 0f; offsetY = 0f }) {
                Text("${(zoom * 100).toInt()}% ↺")
            }
        }

        Box(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .pointerInput(selected) {
                    detectTransformGestures { _, pan, gestureZoom, _ ->
                        zoom = (zoom * gestureZoom).coerceIn(1f, 6f)
                        offsetX += pan.x
                        offsetY += pan.y
                    }
                },
            contentAlignment = Alignment.Center
        ) {
            if (selected != null) {
                AsyncImage(
                    model = api.frameUrl(selected!!.sopUid, frameIdx),
                    contentDescription = "DICOM Frame",
                    contentScale = ContentScale.Fit,
                    modifier = Modifier
                        .fillMaxSize()
                        .graphicsLayer(
                            scaleX = zoom,
                            scaleY = zoom,
                            translationX = offsetX,
                            translationY = offsetY
                        )
                )
            }
        }

        if (selected != null && selected!!.numberOfFrames > 1) {
            Row(
                modifier = Modifier.fillMaxWidth().background(SurfaceBg).padding(horizontal = 12.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Button(onClick = { playing = !playing }) {
                    Text(if (playing) "Pause" else "Play Cine")
                }
                Spacer(Modifier.width(10.dp))
                Text("${frameIdx + 1} / ${selected!!.numberOfFrames}", color = Color.White)
            }
        }

        LazyRow(
            modifier = Modifier.fillMaxWidth().background(SurfaceBg).padding(8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            items(instances) { inst ->
                val isSel = selected?.sopUid == inst.sopUid
                Box(
                    modifier = Modifier
                        .size(84.dp)
                        .clip(RoundedCornerShape(6.dp))
                        .border(2.dp, if (isSel) AccentCyan else Color.DarkGray, RoundedCornerShape(6.dp))
                        .clickable {
                            playing = false
                            frameIdx = 0
                            zoom = 1f
                            offsetX = 0f
                            offsetY = 0f
                            selected = inst
                        }
                ) {
                    AsyncImage(
                        model = api.frameUrl(inst.sopUid, 0),
                        contentDescription = "Thumbnail",
                        contentScale = ContentScale.Crop,
                        modifier = Modifier.fillMaxSize()
                    )
                }
            }
        }
    }
}
