package ng.gov.igr.field.core

import java.io.IOException

/**
 * Uploads the offline queue in batches and records what the server did with each event.
 *
 * Rules:
 *  - Oldest first, so a trader's registration reaches the server before the ticket issued to them.
 *  - `applied` and `already_applied` both mean done: sending twice is always safe.
 *  - `rejected` is final and shown to the agent, except `unresolved` (the event it depends on has
 *    not reached the server yet), which is retried later.
 *  - If an event depends on one the server rejected, it can never succeed: reject it locally.
 *  - Network trouble, an expired login or an unregistered device stops the run and leaves
 *    everything pending. Nothing is ever lost.
 */
class SyncEngine(
    private val api: FieldApi,
    private val store: EventStore,
    private val deviceCode: String,
    private val batchSize: Int = 100,
) {
    sealed interface Outcome {
        data class Done(val applied: Int, val rejected: Int, val waiting: Int) : Outcome
        data class NeedsLogin(val applied: Int) : Outcome
        data class DeviceNotRegistered(val message: String) : Outcome
        data class Offline(val applied: Int, val reason: String) : Outcome
        data class ServerProblem(val applied: Int, val message: String) : Outcome
    }

    suspend fun run(): Outcome {
        var applied = 0
        var rejected = 0
        val tried = mutableSetOf<String>()
        while (true) {
            // Fetch a little more than a batch so events already tried this run don't starve the rest.
            val batch = store.pending(batchSize + tried.size).filter { it.clientUuid !in tried }.take(batchSize)
            if (batch.isEmpty()) break
            val toSend = mutableListOf<QueuedEvent>()
            for (e in batch) {
                tried += e.clientUuid
                if (hasRejectedDependency(e)) {
                    store.markRejected(e.clientUuid, DEPENDENCY_REJECTED)
                    rejected++
                } else {
                    toSend += e
                }
            }
            if (toSend.isEmpty()) continue
            val response = try {
                api.sync(SyncRequest(deviceCode, toSend.map { it.toWire() }))
            } catch (e: ApiException) {
                return when {
                    e.isUnauthorized -> Outcome.NeedsLogin(applied)
                    e.isDeviceProblem -> Outcome.DeviceNotRegistered(e.detail.message)
                    else -> Outcome.ServerProblem(applied, e.detail.message)
                }
            } catch (e: IOException) {
                return Outcome.Offline(applied, e.message ?: "No connection")
            }
            val byId = response.results.associateBy { it.clientUuid }
            for (e in toSend) {
                val r = byId[e.clientUuid]
                when {
                    r == null -> store.markRetry(e.clientUuid, null)
                    r.status == "applied" || r.status == "already_applied" -> { store.markSynced(e.clientUuid, r.result); applied++ }
                    // Results are handled in capture order, so a registration rejected in this same
                    // batch is already marked: tell the agent now rather than at the next sync.
                    r.error?.code == "unresolved" && hasRejectedDependency(e) -> { store.markRejected(e.clientUuid, DEPENDENCY_REJECTED); rejected++ }
                    r.error?.code == "unresolved" -> store.markRetry(e.clientUuid, r.error)
                    else -> { store.markRejected(e.clientUuid, r.error ?: ApiErrorDetail()); rejected++ }
                }
            }
        }
        val waiting = store.pending(Int.MAX_VALUE).size
        return Outcome.Done(applied, rejected, waiting)
    }

    private suspend fun hasRejectedDependency(e: QueuedEvent) = e.dependsOn().any { store.status(it) == EventStatus.REJECTED }

    private companion object {
        val DEPENDENCY_REJECTED = ApiErrorDetail("dependency_rejected",
            "The registration this depends on was rejected. Fix that first, then capture this again.")
    }
}
