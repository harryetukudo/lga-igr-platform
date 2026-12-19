# kotlinx.serialization: keep generated serializers for the wire models in :core
-keepattributes *Annotation*, InnerClasses
-keepclassmembers class ng.gov.igr.field.core.** {
    *** Companion;
    kotlinx.serialization.KSerializer serializer(...);
}
-keep,includedescriptorclasses class ng.gov.igr.field.core.**$$serializer { *; }
# BouncyCastle Ed25519 used for offline receipt checks
-keep class org.bouncycastle.crypto.signers.Ed25519Signer { *; }
-keep class org.bouncycastle.crypto.params.Ed25519PublicKeyParameters { *; }
-dontwarn org.bouncycastle.**
-dontwarn okhttp3.internal.platform.**
-dontwarn org.conscrypt.**
