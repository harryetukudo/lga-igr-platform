package ng.gov.igr.field.data

import android.content.Context
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Index
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.Transaction
import kotlinx.coroutines.flow.Flow

/** The offline queue: one row per thing the agent captured, until the server has applied it. */
@Entity(tableName = "events", indices = [Index("status", "capturedEpoch")])
data class EventEntity(
    @PrimaryKey val clientUuid: String,
    val kind: String,
    val capturedAt: String,          // ISO-8601 with offset, sent to the server as-is
    val capturedEpoch: Long,         // for ordering
    val payload: String,             // JSON
    val status: String,              // PENDING | SYNCED | REJECTED
    val attempts: Int = 0,
    val errorCode: String? = null,
    val errorMessage: String? = null,
    val result: String? = null,      // JSON from the server
    val summary: String,             // one line for the queue screen, e.g. "Ticket: Ada Eze, Daily ticket"
    val updatedAt: Long,
)

/**
 * Payers this phone knows: ones the agent registered (until synced and expired) and ones found by
 * an online search. Registered here = has a clientUuid event; found online = serverId only.
 */
@Entity(tableName = "payers", indices = [Index("name")])
data class PayerEntity(
    @PrimaryKey val key: String,     // event clientUuid, or "srv-<id>" for a payer found online
    val serverId: Long?,
    val payerNo: String?,
    val name: String,
    val phone: String?,
    val payerType: String,
    val locationId: Long?,
    val registeredHere: Boolean,
    val createdAt: Long,
)

@Entity(tableName = "assets", indices = [Index("payerKey")])
data class AssetEntity(
    @PrimaryKey val key: String,     // event clientUuid
    val payerKey: String,
    val serverId: Long?,
    val assetType: String,
    val identifier: String,
    val createdAt: Long,
)

@Entity(tableName = "tickets", indices = [Index("createdAt")])
data class TicketEntity(
    @PrimaryKey val clientUuid: String,
    val payerKey: String,
    val payerName: String,
    val itemCode: String,
    val itemName: String,
    val estimateKobo: Long?,
    val billRef: String? = null,     // filled in after sync
    val amountKobo: Long? = null,    // the server's figure, after exemptions
    val createdAt: Long,
)

@Entity(tableName = "inspections", indices = [Index("createdAt")])
data class InspectionEntity(
    @PrimaryKey val clientUuid: String,
    val verdict: String,             // valid | invalid | no_receipt
    val receiptNo: String?,
    val payerName: String?,
    val amountKobo: Long?,
    val paidToday: Boolean?,
    val serverValid: Boolean? = null, // the server's re-check (catches reversed payments)
    val createdAt: Long,
)

@Entity(tableName = "kv")
data class KvEntity(@PrimaryKey val key: String, val value: String)

data class QueueCounts(val pending: Int, val rejected: Int)

@Dao
interface EventDao {
    @Insert(onConflict = OnConflictStrategy.ABORT) suspend fun insert(e: EventEntity)
    @Query("SELECT * FROM events WHERE status='PENDING' ORDER BY capturedEpoch, clientUuid LIMIT :limit")
    suspend fun pending(limit: Int): List<EventEntity>
    @Query("SELECT * FROM events WHERE clientUuid=:id") suspend fun get(id: String): EventEntity?
    @Query("UPDATE events SET status='SYNCED', result=:result, errorCode=NULL, errorMessage=NULL, updatedAt=:now WHERE clientUuid=:id")
    suspend fun markSynced(id: String, result: String?, now: Long)
    @Query("UPDATE events SET status='REJECTED', errorCode=:code, errorMessage=:message, updatedAt=:now WHERE clientUuid=:id")
    suspend fun markRejected(id: String, code: String, message: String, now: Long)
    @Query("UPDATE events SET attempts=attempts+1, errorCode=:code, errorMessage=:message, updatedAt=:now WHERE clientUuid=:id")
    suspend fun markRetry(id: String, code: String?, message: String?, now: Long)
    @Query("SELECT * FROM events ORDER BY CASE status WHEN 'REJECTED' THEN 0 WHEN 'PENDING' THEN 1 ELSE 2 END, capturedEpoch DESC LIMIT 300")
    fun observeQueue(): Flow<List<EventEntity>>
    @Query("SELECT sum(status='PENDING') AS pending, sum(status='REJECTED') AS rejected FROM events")
    fun observeCounts(): Flow<QueueCounts?>
    @Query("DELETE FROM events WHERE clientUuid=:id AND status='REJECTED'") suspend fun dismissRejected(id: String)
    @Query("DELETE FROM events WHERE status='SYNCED' AND updatedAt < :before") suspend fun purgeSynced(before: Long): Int
}

@Dao
interface RecordDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun upsertPayer(p: PayerEntity)
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun upsertPayers(p: List<PayerEntity>)
    @Insert(onConflict = OnConflictStrategy.ABORT) suspend fun insertAsset(a: AssetEntity)
    @Insert(onConflict = OnConflictStrategy.ABORT) suspend fun insertTicket(t: TicketEntity)
    @Insert(onConflict = OnConflictStrategy.ABORT) suspend fun insertInspection(i: InspectionEntity)

    @Query("SELECT * FROM payers WHERE key=:key") suspend fun payer(key: String): PayerEntity?
    @Query("""SELECT * FROM payers WHERE :q = '' OR name LIKE '%' || :q || '%' OR phone LIKE :q || '%' OR payerNo = upper(:q)
              ORDER BY registeredHere DESC, createdAt DESC LIMIT 50""")
    fun searchPayers(q: String): Flow<List<PayerEntity>>
    @Query("SELECT * FROM assets WHERE payerKey=:payerKey ORDER BY createdAt DESC") suspend fun assetsOf(payerKey: String): List<AssetEntity>

    @Query("UPDATE payers SET serverId=:serverId, payerNo=:payerNo WHERE key=:key") suspend fun payerSynced(key: String, serverId: Long?, payerNo: String?)
    @Query("UPDATE assets SET serverId=:serverId WHERE key=:key") suspend fun assetSynced(key: String, serverId: Long?)
    @Query("UPDATE tickets SET billRef=:billRef, amountKobo=:amount WHERE clientUuid=:id") suspend fun ticketSynced(id: String, billRef: String?, amount: Long?)
    @Query("UPDATE inspections SET serverValid=:valid WHERE clientUuid=:id") suspend fun inspectionSynced(id: String, valid: Boolean?)

    @Query("SELECT * FROM tickets WHERE createdAt >= :since ORDER BY createdAt DESC") fun observeTickets(since: Long): Flow<List<TicketEntity>>
    @Query("SELECT * FROM inspections WHERE createdAt >= :since ORDER BY createdAt DESC") fun observeInspections(since: Long): Flow<List<InspectionEntity>>
    @Query("SELECT count(*) FROM payers WHERE registeredHere AND createdAt >= :since") fun observeRegistered(since: Long): Flow<Int>

    // Data minimisation: personal data stays on the phone only as long as the agent needs it.
    @Query("""DELETE FROM tickets WHERE createdAt < :before AND clientUuid IN (SELECT clientUuid FROM events WHERE status='SYNCED')""")
    suspend fun purgeTickets(before: Long): Int
    @Query("DELETE FROM inspections WHERE createdAt < :before AND clientUuid IN (SELECT clientUuid FROM events WHERE status='SYNCED')")
    suspend fun purgeInspections(before: Long): Int
    @Query("""DELETE FROM payers WHERE createdAt < :before
              AND (registeredHere = 0 OR key NOT IN (SELECT clientUuid FROM events WHERE status != 'SYNCED'))
              AND key NOT IN (SELECT payerKey FROM tickets) AND key NOT IN (SELECT payerKey FROM assets)""")
    suspend fun purgePayers(before: Long): Int
    @Query("DELETE FROM assets WHERE createdAt < :before AND key IN (SELECT clientUuid FROM events WHERE status='SYNCED')")
    suspend fun purgeAssets(before: Long): Int

    @Query("SELECT value FROM kv WHERE key=:key") suspend fun kv(key: String): String?
    @Query("SELECT value FROM kv WHERE key=:key") fun observeKv(key: String): Flow<String?>
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun putKv(e: KvEntity)

    @Transaction
    suspend fun wipePersonalData() {
        clearPayers(); clearAssets(); clearTickets(); clearInspections()
    }
    @Query("DELETE FROM payers") suspend fun clearPayers()
    @Query("DELETE FROM assets") suspend fun clearAssets()
    @Query("DELETE FROM tickets") suspend fun clearTickets()
    @Query("DELETE FROM inspections") suspend fun clearInspections()
}

@Database(
    entities = [EventEntity::class, PayerEntity::class, AssetEntity::class, TicketEntity::class, InspectionEntity::class, KvEntity::class],
    version = 1,
    exportSchema = true,
)
abstract class FieldDb : RoomDatabase() {
    abstract fun events(): EventDao
    abstract fun records(): RecordDao

    companion object {
        fun open(context: Context): FieldDb =
            Room.databaseBuilder(context, FieldDb::class.java, "field.db").build()
    }
}
