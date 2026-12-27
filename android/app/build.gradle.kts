plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

// The bot code is in the repo root directory; only this list goes into the APK (no tests, data or .env).
val syncPython = tasks.register<Sync>("syncPython") {
    from(rootDir.parentFile) {
        include("*.py", "gui/*.py", "gui/index.html", "tools/setup.py", "ml/**/*.py", "settings_admin/*.py")
        exclude("**/tests/**", "**/test_*.py", "conftest.py", "android/**")
    }
    into(layout.buildDirectory.dir("python-src"))
}

android {
    namespace = "pl.cryptobot"
    compileSdk = 35

    defaultConfig {
        applicationId = "pl.cryptobot"
        minSdk = 26
        targetSdk = 35
        versionCode = 12
        versionName = "0.2.0-beta5"
        ndk { abiFilters += "arm64-v8a" }
    }
    buildTypes {
        getByName("release") {
            applicationIdSuffix = ".beta"
            manifestPlaceholders["appLabel"] = "CryptoBot Beta"
        }
        getByName("debug") {
            applicationIdSuffix = ".beta.debug"
            manifestPlaceholders["appLabel"] = "CryptoBot Test"
        }
    }
    testOptions { unitTests.isIncludeAndroidResources = true }
    buildFeatures { compose = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

chaquopy {
    defaultConfig {
        version = "3.10"
        System.getenv("CHAQUOPY_BUILD_PYTHON")?.let { buildPython(it) }
        extractPackages("ml", "gui", "tools")
        pip {
            install("requests")
            install("python-dotenv")
            install("tzdata")
            install("numpy==1.23.3")
            install("pandas==2.1.3")
            install("scipy==1.8.1")
            install("scikit-learn==1.3.2")
            install("joblib")
        }
    }
    sourceSets {
        getByName("main") { srcDir(layout.buildDirectory.dir("python-src").get().asFile) }
    }
}

tasks.matching { it.name.endsWith("PythonSources") }.configureEach { dependsOn(syncPython) }

dependencies {
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.14.1")
    testImplementation("androidx.compose.ui:ui-test-junit4")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.9.3")
}

tasks.withType<Test>().configureEach {
    systemProperty("robolectric.dependency.repo.url", "https://repo.maven.apache.org/maven2")
}
