// Kotlin plugins are declared once here so :core and :app share one Kotlin plugin version.
// The Android and KSP plugins are declared only in :app, so `-Pigr.coreOnly` builds never need
// Google's repository or the Android SDK.
plugins {
    alias(libs.plugins.kotlin.jvm) apply false
    alias(libs.plugins.kotlin.serialization) apply false
    alias(libs.plugins.kotlin.compose) apply false
}
