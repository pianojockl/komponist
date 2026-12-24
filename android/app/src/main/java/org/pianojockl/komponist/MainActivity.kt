package org.pianojockl.komponist

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import org.pianojockl.komponist.ui.KomponistRoot
import org.pianojockl.komponist.ui.KomponistTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            KomponistTheme {
                KomponistRoot()
            }
        }
    }
}
