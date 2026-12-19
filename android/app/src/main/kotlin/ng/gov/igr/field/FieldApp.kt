package ng.gov.igr.field

import android.app.Application
import ng.gov.igr.field.core.OkHttpFieldApi
import ng.gov.igr.field.data.FieldDb
import ng.gov.igr.field.data.Repository
import ng.gov.igr.field.data.RoomEventStore
import ng.gov.igr.field.data.SecureStore
import ng.gov.igr.field.sync.SyncWorker

/** Builds the app's single instances by hand: small enough that a DI framework would only add weight. */
class FieldApp : Application() {
    lateinit var repository: Repository
        private set

    override fun onCreate() {
        super.onCreate()
        val secure = SecureStore(this)
        val db = FieldDb.open(this)
        val api = OkHttpFieldApi(BuildConfig.SERVER_URL, token = { secure.token })
        repository = Repository(api, db, RoomEventStore(db), secure)
        SyncWorker.schedulePeriodic(this)
    }
}
