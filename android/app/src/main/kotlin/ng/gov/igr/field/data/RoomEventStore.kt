package ng.gov.igr.field.data

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import ng.gov.igr.field.core.ApiErrorDetail
import ng.gov.igr.field.core.EventKind
import ng.gov.igr.field.core.EventStatus
import ng.gov.igr.field.core.EventStore
import ng.gov.igr.field.core.FieldJson
import ng.gov.igr.field.core.QueuedEvent
import ng.gov.igr.field.core.Results
import java.time.OffsetDateTime

/** Core's queue interface on top of Room. Also copies server results into the agent's records. */
class RoomEventStore(private val db: FieldDb, private val now: () -> Long = System::currentTimeMillis) : EventStore {
    private val events = db.events()
    private val records = db.records()

    suspend fun enqueue(e: QueuedEvent, summary: String) = events.insert(
        EventEntity(
            clientUuid = e.clientUuid, kind = e.kind.wire, capturedAt = e.toWire().capturedAt,
            capturedEpoch = e.capturedAt.toInstant().toEpochMilli(), payload = e.payload.toString(),
            status = EventStatus.PENDING.name, summary = summary, updatedAt = now(),
        )
    )

    override suspend fun pending(limit: Int): List<QueuedEvent> = events.pending(limit).map { it.toQueued() }

    override suspend fun status(clientUuid: String): EventStatus? = events.get(clientUuid)?.let { EventStatus.valueOf(it.status) }

    override suspend fun markSynced(clientUuid: String, result: JsonElement?) {
        events.markSynced(clientUuid, result?.toString(), now())
        when (events.get(clientUuid)?.kind?.let(EventKind::fromWire)) {
            EventKind.REGISTER_PAYER -> records.payerSynced(clientUuid, Results.payerId(result), Results.payerNo(result))
            EventKind.REGISTER_ASSET -> records.assetSynced(clientUuid, Results.assetId(result))
            EventKind.ISSUE_BILL -> records.ticketSynced(clientUuid, Results.billRef(result), Results.amountKobo(result))
            EventKind.INSPECTION -> records.inspectionSynced(clientUuid, Results.serverCheckValid(result))
            null -> {}
        }
    }

    override suspend fun markRejected(clientUuid: String, error: ApiErrorDetail) =
        events.markRejected(clientUuid, error.code, error.message, now())

    override suspend fun markRetry(clientUuid: String, error: ApiErrorDetail?) =
        events.markRetry(clientUuid, error?.code, error?.message, now())

    private fun EventEntity.toQueued() = QueuedEvent(
        clientUuid = clientUuid,
        kind = EventKind.fromWire(kind),
        capturedAt = OffsetDateTime.parse(capturedAt),
        payload = FieldJson.parseToJsonElement(payload) as JsonObject,
        status = EventStatus.valueOf(status),
        attempts = attempts,
        error = errorCode?.let { ApiErrorDetail(it, errorMessage ?: "") },
        result = result?.let(FieldJson::parseToJsonElement),
    )
}
