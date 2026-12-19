package ng.gov.igr.field.sync

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import ng.gov.igr.field.FieldApp
import ng.gov.igr.field.core.SyncEngine
import java.util.concurrent.TimeUnit

/** Uploads the queue whenever there is network: every 15 minutes, and right after each capture. */
class SyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val repo = (applicationContext as FieldApp).repository
        return when (repo.sync()) {
            is SyncEngine.Outcome.Done -> Result.success()
            is SyncEngine.Outcome.Offline, is SyncEngine.Outcome.ServerProblem -> Result.retry()
            // Needs the agent: sign in again, or the supervisor must register the phone.
            is SyncEngine.Outcome.NeedsLogin, is SyncEngine.Outcome.DeviceNotRegistered -> Result.failure()
        }
    }

    companion object {
        private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        fun schedulePeriodic(context: Context) {
            val req = PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES)
                .setConstraints(online)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 1, TimeUnit.MINUTES)
                .build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork("sync-periodic", ExistingPeriodicWorkPolicy.KEEP, req)
        }

        /** Soon after a capture, when there is network. Repeated calls collapse into one. */
        fun syncSoon(context: Context) {
            val req = OneTimeWorkRequestBuilder<SyncWorker>()
                .setConstraints(online)
                .setInitialDelay(20, TimeUnit.SECONDS)   // batch several quick captures into one upload
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork("sync-soon", ExistingWorkPolicy.REPLACE, req)
        }
    }
}
