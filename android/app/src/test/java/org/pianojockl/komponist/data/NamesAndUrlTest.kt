package org.pianojockl.komponist.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class NamesAndUrlTest {
    @Test
    fun sanitizesProjectNames() {
        assertEquals("My Score", ProjectStore.sanitizeName("  My   Score  "))
        assertEquals("Untitled", ProjectStore.sanitizeName("   "))
        assertEquals(80, ProjectStore.sanitizeName("x".repeat(120)).length)
    }

    @Test
    fun makesSafeLyFileNames() {
        assertEquals("scene.ly", ProjectStore.safeLyFileName("scene"))
        assertEquals("scene.ly", ProjectStore.safeLyFileName("scene.ly"))
        assertEquals("my_score.ly", ProjectStore.safeLyFileName("../my score.ly"))
        assertEquals("score.ly", ProjectStore.safeLyFileName(".ly"))
        assertEquals("score.ly", ProjectStore.safeLyFileName("..."))
    }

    @Test
    fun requiresHttpsServerUrls() {
        assertNull(ServerUrl.validate("https://komponist.example.org"))
        assertNotNull(ServerUrl.validate("http://komponist.example.org"))
        assertNotNull(ServerUrl.validate(""))
        assertNotNull(ServerUrl.validate("https://bad url.example"))
    }
}
