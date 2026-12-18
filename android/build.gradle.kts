// AGP 9.2 traz Kotlin embutido (KGP 2.2.10): não há plugin Kotlin separado.
// Compatível com o build-tools 36.0.0 já instalado (AGP 9.3+ exige 37).
plugins {
    id("com.android.application") version "9.2.1" apply false
}
