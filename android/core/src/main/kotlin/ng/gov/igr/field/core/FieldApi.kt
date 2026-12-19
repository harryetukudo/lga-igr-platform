package ng.gov.igr.field.core

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.KSerializer
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

/** An HTTP answer the app must react to (401: log in again; 403 device: not registered...). */
class ApiException(val status: Int, val detail: ApiErrorDetail) : Exception("${detail.code}: ${detail.message}") {
    val isUnauthorized get() = status == 401
    val isDeviceProblem get() = status == 403 && detail.code == "device"
}

/** The server calls the field app makes. An interface so the sync logic can be tested without HTTP. */
interface FieldApi {
    suspend fun login(username: String, password: String): LoginResponse
    suspend fun bootstrap(): Bootstrap
    suspend fun sync(request: SyncRequest): SyncResponse
    suspend fun searchPayers(query: String): List<PayerSummary>
}

val FieldJson = Json {
    ignoreUnknownKeys = true      // the server may add fields; old apps must keep working
    explicitNulls = false
    encodeDefaults = true
}

class OkHttpFieldApi(
    baseUrl: String,
    private val token: () -> String?,
    client: OkHttpClient? = null,
) : FieldApi {
    private val base: HttpUrl = baseUrl.trimEnd('/').toHttpUrl()
    private val http = client ?: OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(90, TimeUnit.SECONDS)        // a big batch on a slow 2G/3G link
        .writeTimeout(90, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()
    private val jsonType = "application/json; charset=utf-8".toMediaType()

    override suspend fun login(username: String, password: String): LoginResponse =
        post("api/v1/auth/login", FieldJson.encodeToString(LoginRequest.serializer(), LoginRequest(username, password)),
            LoginResponse.serializer(), auth = false)

    override suspend fun bootstrap(): Bootstrap = get("api/v1/field/bootstrap", Bootstrap.serializer())

    override suspend fun sync(request: SyncRequest): SyncResponse =
        post("api/v1/field/sync", FieldJson.encodeToString(SyncRequest.serializer(), request), SyncResponse.serializer())

    override suspend fun searchPayers(query: String): List<PayerSummary> =
        get("api/v1/payers", ListSerializer(PayerSummary.serializer()), "q" to query, "limit" to "30")

    private suspend fun <T> get(path: String, ser: KSerializer<T>, vararg query: Pair<String, String>): T {
        val url = base.newBuilder().addPathSegments(path).apply { query.forEach { addQueryParameter(it.first, it.second) } }.build()
        return call(Request.Builder().url(url).get(), ser, auth = true)
    }

    private suspend fun <T> post(path: String, body: String, ser: KSerializer<T>, auth: Boolean = true): T =
        call(Request.Builder().url(base.newBuilder().addPathSegments(path).build()).post(body.toRequestBody(jsonType)), ser, auth)

    private suspend fun <T> call(builder: Request.Builder, ser: KSerializer<T>, auth: Boolean): T = withContext(Dispatchers.IO) {
        if (auth) token()?.let { builder.header("Authorization", "Bearer $it") }
        builder.header("Accept", "application/json")
        http.newCall(builder.build()).execute().use { resp ->
            val text = resp.body.string()
            if (!resp.isSuccessful) throw ApiException(resp.code, parseError(resp.code, text))
            try {
                FieldJson.decodeFromString(ser, text)
            } catch (e: Exception) {
                throw IOException("Unexpected response from server", e)
            }
        }
    }

    private fun parseError(code: Int, text: String): ApiErrorDetail = try {
        val detail = (FieldJson.parseToJsonElement(text) as JsonObject)["detail"]
        FieldJson.decodeFromJsonElement(ApiErrorDetail.serializer(), detail!!)
    } catch (e: Exception) {
        ApiErrorDetail("http_$code", if (code >= 500) "The server had a problem. Try again later." else "Request failed ($code)")
    }
}
