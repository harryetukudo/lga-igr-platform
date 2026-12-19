pluginManagement {
    repositories {
        google {
            // Only Android artifacts come from Google's repository; everything else from Maven Central.
            content {
                includeGroupAndSubgroups("com.android")
                includeGroupAndSubgroups("androidx")
                includeGroupAndSubgroups("com.google.android")
                includeGroupAndSubgroups("com.google.mlkit")
                includeGroupAndSubgroups("com.google.firebase")
                includeGroupAndSubgroups("com.google.testing.platform")
            }
        }
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google {
            // Only Android artifacts come from Google's repository; everything else from Maven Central.
            content {
                includeGroupAndSubgroups("com.android")
                includeGroupAndSubgroups("androidx")
                includeGroupAndSubgroups("com.google.android")
                includeGroupAndSubgroups("com.google.mlkit")
                includeGroupAndSubgroups("com.google.firebase")
                includeGroupAndSubgroups("com.google.testing.platform")
            }
        }
        mavenCentral()
    }
}
rootProject.name = "igr-field"

// :core is plain Kotlin and builds anywhere. :app needs the Android SDK; pass -Pigr.coreOnly
// to build and test :core on a machine (or CI job) without it.
include(":core")
if (!providers.gradleProperty("igr.coreOnly").isPresent) include(":app")
