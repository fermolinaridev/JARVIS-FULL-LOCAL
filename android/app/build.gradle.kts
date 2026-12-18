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

    testOptions {
        unitTests.isReturnDefaultValues = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    // Só testes na JVM: o app em si não tem dependências além da plataforma.
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20261213") // implementação real do org.json (no Android ela vem da plataforma)
}
