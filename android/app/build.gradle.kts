plugins {
    id("com.android.application")              // on the root build classpath (see ../build.gradle.kts)
    id("org.jetbrains.kotlin.android")          // version comes from the root build (same Kotlin artifact)
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
    id("com.google.devtools.ksp")
}

// Server address baked into each build. Override per deployment:
//   ./gradlew assembleRelease -Pigr.serverUrl=https://revenue.yourlga.gov.ng/
val releaseServer = providers.gradleProperty("igr.serverUrl").getOrElse("https://revenue.example.gov.ng/")
val debugServer = providers.gradleProperty("igr.debugServerUrl").getOrElse("http://10.0.2.2:8000/") // emulator -> host

android {
    namespace = "ng.gov.igr.field"
    compileSdk = 36

    defaultConfig {
        applicationId = "ng.gov.igr.field"
        minSdk = 26          // Android 8.0: covers the low-cost phones agents actually carry
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildTypes {
        debug {
            applicationIdSuffix = ".debug"
            buildConfigField("String", "SERVER_URL", "\"$debugServer\"")
        }
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            buildConfigField("String", "SERVER_URL", "\"$releaseServer\"")
            require(releaseServer.startsWith("https://")) { "igr.serverUrl must be https" }
        }
    }
    testOptions {
        unitTests.isIncludeAndroidResources = true
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    packaging {
        resources.excludes += setOf("META-INF/versions/9/OSGI-INF/MANIFEST.MF", "META-INF/{AL2.0,LGPL2.1}")
    }
}

kotlin {
    compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) }
}

ksp {
    arg("room.schemaLocation", "$projectDir/schemas")   // schema history, for safe migrations later
}

dependencies {
    implementation(project(":core"))

    implementation(libs.androidx.core)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.viewmodel)
    implementation(libs.androidx.lifecycle.runtime)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.material3)
    implementation(libs.compose.icons)
    implementation(libs.compose.ui.tooling.preview)
    debugImplementation(libs.compose.ui.tooling)

    implementation(libs.room.runtime)
    implementation(libs.room.ktx)
    ksp(libs.room.compiler)
    implementation(libs.work.runtime)

    implementation(libs.camerax.camera2)
    implementation(libs.camerax.lifecycle)
    implementation(libs.camerax.view)
    implementation(libs.mlkit.barcode)      // bundled model: scanning works offline, no Play download

    // JVM tests of the real Room database and sync wiring (Robolectric; no emulator needed)
    testImplementation(libs.junit4)
    testImplementation(libs.robolectric)
    testImplementation(libs.androidx.test.core)
    testImplementation(libs.coroutines.test)
}
