import java.util.Properties

plugins {
    id("com.android.application")
}

// Chave de release fora do projeto (docs/RELEASE.md). Sem ela, o release sai sem assinatura.
val signing = Properties().apply {
    val f = file(System.getenv("JARVIS_SIGNING") ?: "${System.getProperty("user.home")}/.jarvis-os/signing.properties")
    if (f.isFile) f.inputStream().use { load(it) }
}

android {
    namespace = "net.jarvis.os"
    compileSdk = 36
    buildToolsVersion = "36.0.0"

    defaultConfig {
        applicationId = "net.jarvis.os"
        // 24 cobre o Galaxy A20 (API 30) e os aparelhos secundários mais antigos.
        minSdk = 26
        targetSdk = 36
        versionCode = 10
        versionName = "1.6.0"
        testInstrumentationRunner = "android.test.InstrumentationTestRunner" // da plataforma, sem AndroidX
        ndk { abiFilters += listOf("arm64-v8a", "armeabi-v7a") } // libvosk: sem emulador x86
    }

    if (signing.isNotEmpty()) signingConfigs.create("release") {
        storeFile = file(signing.getProperty("storeFile"))
        storePassword = signing.getProperty("storePassword")
        keyAlias = signing.getProperty("keyAlias")
        keyPassword = signing.getProperty("storePassword")
    }

    buildTypes {
        debug { applicationIdSuffix = ".debug" } // instala ao lado do release, sem apagar os dados dele
        release {
            isMinifyEnabled = false // JNA usa reflexão; o tamanho é quase todo do modelo de voz
            signingConfig = signingConfigs.findByName("release")
        }
    }

    useLibrary("android.test.runner")
    useLibrary("android.test.base")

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
