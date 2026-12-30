plugins {
    id("com.android.application") version "8.11.1"
    id("org.jetbrains.kotlin.android") version "2.2.20"
    id("org.jetbrains.kotlin.plugin.compose") version "2.2.20"
}

android {
    namespace = "app.luminux.android"
    compileSdk = 36
    defaultConfig {
        applicationId = "app.luminux.android"
        minSdk = 26
        targetSdk = 36
        versionCode = providers.gradleProperty("buildNumber").get().toInt()
        versionName = "0.7." + versionCode + "-alpha"
    }
    packaging { jniLibs { useLegacyPackaging = true; keepDebugSymbols += "**/lib*.so" } }
    sourceSets.getByName("main") {
        java.srcDirs("../build/terminal/terminal-emulator/src/main/java", "../build/terminal/terminal-view/src/main/java")
        res.srcDir("../build/terminal/terminal-view/src/main/res")
    }
    buildFeatures { compose = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    testOptions {
        unitTests.isIncludeAndroidResources = true
        unitTests.all {
            it.maxHeapSize = "3g"
            if (!file("build/driver-samples").exists()) {
                it.filter.excludeTestsMatching("app.luminux.android.DriverTest.publishedPackages")
            }
            it.systemProperty("robolectric.dependency.repo.url", "https://maven-central.storage-download.googleapis.com/maven2")
        }
    }
}
kotlin { jvmToolchain(17) }
dependencies {
    implementation("com.google.crypto.tink:tink-android:1.24.0")
    implementation("org.apache.commons:commons-compress:1.28.0")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.9.4")
    implementation("androidx.lifecycle:lifecycle-viewmodel-ktx:2.9.4")
    implementation("androidx.webkit:webkit:1.14.0")
    implementation("androidx.activity:activity-compose:1.11.0")
    implementation("androidx.compose.material3:material3:1.5.0-alpha06")
    implementation("androidx.compose.material:material-icons-extended:1.7.8")
    implementation("androidx.compose.ui:ui:1.9.3")
    implementation("androidx.compose.foundation:foundation:1.9.3")
    implementation("androidx.compose.animation:animation:1.9.3")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.16")
    testImplementation("androidx.compose.ui:ui-test-junit4:1.9.3")
}
