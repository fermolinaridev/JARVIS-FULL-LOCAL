plugins {
    id("com.android.application")
}

android {
    namespace = "net.jarvis.os"
    compileSdk = 36
    buildToolsVersion = "36.0.0"

    defaultConfig {
        applicationId = "net.jarvis.os"
        // 24 cobre o Galaxy A20 (API 30) e os aparelhos secundários mais antigos.
        minSdk = 24
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
