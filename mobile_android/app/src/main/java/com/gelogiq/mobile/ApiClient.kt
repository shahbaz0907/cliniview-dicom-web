package com.gelogiq.mobile

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

data class StudySummary(
    val studyUid: String,
    val patientName: String,
    val patientId: String,
    val studyDate: String,
    val studyDescription: String,
    val modality: String,
    val imageCount: Int,
    val cineCount: Int
)

data class DicomInstance(
    val sopUid: String,
    val instanceNumber: Int,
    val rows: Int,
    val columns: Int,
    val numberOfFrames: Int
)

class ApiClient(var baseUrl: String, var token: String = "") {
    private val client = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    private fun cleanBase(): String = baseUrl.trim().trimEnd('/')

    suspend fun login(username: String, password: String): Result<String> = withContext(Dispatchers.IO) {
        try {
            val payload = JSONObject().apply {
                put("username", username.trim())
                put("password", password)
            }
            val req = Request.Builder()
                .url("${cleanBase()}/api/auth/login")
                .post(payload.toString().toRequestBody(jsonMedia))
                .build()
            client.newCall(req).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    val detail = runCatching { JSONObject(body).optString("detail") }.getOrNull()
                    return@withContext Result.failure(Exception(detail?.ifBlank { null } ?: "HTTP ${resp.code}"))
                }
                val tok = JSONObject(body).optString("token", "")
                if (tok.isBlank()) return@withContext Result.failure(Exception("Missing session token"))
                token = tok
                Result.success(tok)
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    suspend fun logout() = withContext(Dispatchers.IO) {
        runCatching {
            val req = Request.Builder()
                .url("${cleanBase()}/api/auth/logout")
                .header("Authorization", "Bearer $token")
                .post("{}".toRequestBody(jsonMedia))
                .build()
            client.newCall(req).execute().close()
        }
        token = ""
    }

    suspend fun listStudies(search: String = ""): Result<List<StudySummary>> = withContext(Dispatchers.IO) {
        try {
            val q = URLEncoder.encode(search, "UTF-8")
            val req = Request.Builder()
                .url("${cleanBase()}/api/studies?search=$q")
                .header("Authorization", "Bearer $token")
                .get()
                .build()
            client.newCall(req).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) return@withContext Result.failure(Exception("HTTP ${resp.code}"))
                val arr = JSONObject(body).optJSONArray("studies")
                val out = mutableListOf<StudySummary>()
                if (arr != null) {
                    for (i in 0 until arr.length()) {
                        val o = arr.getJSONObject(i)
                        out.add(
                            StudySummary(
                                studyUid = o.getString("study_instance_uid"),
                                patientName = o.optString("patient_name", "Unknown"),
                                patientId = o.optString("patient_id", "-"),
                                studyDate = o.optString("study_date", "-"),
                                studyDescription = o.optString("study_description", ""),
                                modality = o.optString("modality", "US"),
                                imageCount = o.optInt("image_count", 0),
                                cineCount = o.optInt("cine_count", 0)
                            )
                        )
                    }
                }
                Result.success(out)
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    suspend fun getStudyInstances(studyUid: String): Result<List<DicomInstance>> = withContext(Dispatchers.IO) {
        try {
            val enc = URLEncoder.encode(studyUid, "UTF-8")
            val req = Request.Builder()
                .url("${cleanBase()}/api/studies/$enc")
                .header("Authorization", "Bearer $token")
                .get()
                .build()
            client.newCall(req).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) return@withContext Result.failure(Exception("HTTP ${resp.code}"))
                val arr = JSONObject(body).optJSONArray("instances")
                val out = mutableListOf<DicomInstance>()
                if (arr != null) {
                    for (i in 0 until arr.length()) {
                        val o = arr.getJSONObject(i)
                        out.add(
                            DicomInstance(
                                sopUid = o.getString("sop_instance_uid"),
                                instanceNumber = o.optInt("instance_number", i + 1),
                                rows = o.optInt("rows", 0),
                                columns = o.optInt("columns", 0),
                                numberOfFrames = o.optInt("number_of_frames", 1)
                            )
                        )
                    }
                }
                Result.success(out)
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    fun frameUrl(sopUid: String, frameIndex: Int): String {
        val enc = URLEncoder.encode(sopUid, "UTF-8")
        val tok = URLEncoder.encode(token, "UTF-8")
        return "${cleanBase()}/api/instances/$enc/frame/$frameIndex?token=$tok"
    }

    fun mprSliceUrl(studyUid: String, plane: String, index: Int): String {
        val enc = URLEncoder.encode(studyUid, "UTF-8")
        val tok = URLEncoder.encode(token, "UTF-8")
        return "${cleanBase()}/api/studies/$enc/mpr/slice?plane=$plane&index=$index&token=$tok"
    }

    suspend fun getSyncState(): Result<Pair<String, String>> = withContext(Dispatchers.IO) {
        try {
            val req = Request.Builder()
                .url("${cleanBase()}/api/sync/state")
                .header("Authorization", "Bearer $token")
                .get()
                .build()
            client.newCall(req).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) return@withContext Result.failure(Exception("HTTP ${resp.code}"))
                val s = JSONObject(body).optJSONObject("sync") ?: JSONObject()
                Result.success(Pair(s.optString("study_uid", ""), s.optString("sop_uid", "")))
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    suspend fun updateSyncState(studyUid: String, sopUid: String, frameIndex: Int = 0): Boolean = withContext(Dispatchers.IO) {
        try {
            val payload = JSONObject().apply {
                put("study_uid", studyUid)
                put("sop_uid", sopUid)
                put("frame_index", frameIndex)
            }
            val req = Request.Builder()
                .url("${cleanBase()}/api/sync/state")
                .header("Authorization", "Bearer $token")
                .post(payload.toString().toRequestBody(jsonMedia))
                .build()
            client.newCall(req).execute().use { it.isSuccessful }
        } catch (_: Exception) {
            false
        }
    }

    suspend fun saveClinicalNotes(studyUid: String, notes: String): Boolean = withContext(Dispatchers.IO) {
        try {
            val enc = URLEncoder.encode(studyUid, "UTF-8")
            val payload = JSONObject().apply { put("clinical_notes", notes) }
            val req = Request.Builder()
                .url("${cleanBase()}/api/studies/$enc")
                .header("Authorization", "Bearer $token")
                .put(payload.toString().toRequestBody(jsonMedia))
                .build()
            client.newCall(req).execute().use { it.isSuccessful }
        } catch (_: Exception) {
            false
        }
    }
}
