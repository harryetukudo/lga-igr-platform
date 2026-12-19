// All Gradle plugins load in the root build's classloader, so the Kotlin plugin can see the
// Android plugin. The Android and KSP plugins are added only when :app is part of the build,
// so `-Pigr.coreOnly` builds never need Google's repository or the Android SDK.
buildscript {
    if (!providers.gradleProperty("igr.coreOnly").isPresent) {
        repositories {
            google {
                content {
                    includeGroupAndSubgroups("com.android")
                    includeGroupAndSubgroups("androidx")
                    includeGroupAndSubgroups("com.google.android")
                    includeGroupAndSubgroups("com.google.testing.platform")
                }
            }
            mavenCentral()
        }
        dependencies {
            classpath(libs.gradlePlugin.android)
            classpath(libs.gradlePlugin.ksp)
        }
    }
}

plugins {
    alias(libs.plugins.kotlin.jvm) apply false
    alias(libs.plugins.kotlin.serialization) apply false
    alias(libs.plugins.kotlin.compose) apply false
}
