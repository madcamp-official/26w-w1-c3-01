plugins { id("com.android.application"); id("org.jetbrains.kotlin.android"); id("kotlin-kapt") }
android { namespace = "com.camp.diary"; compileSdk = 34 }
dependencies { implementation("androidx.room:room-runtime:2.6.1"); kapt("androidx.room:room-compiler:2.6.1") }
