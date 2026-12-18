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
        ndk { abiFilters += listOf("arm64-v8a", "armeabi-v7a") } // libvosk: sem emulador x86
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    // Reconhecimento local (Apache 2.0): palavra de ativação e voz sem internet. Traz o JNA.
    implementation("com.alphacephei:vosk-android:0.3.70")
    // Só testes na JVM.
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20261213") // implementação real do org.json (no Android ela vem da plataforma)
}
