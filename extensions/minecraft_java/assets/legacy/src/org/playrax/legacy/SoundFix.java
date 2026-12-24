/*
 * Keeps sound working in Minecraft versions that use Paul Lamb's SoundSystem
 * with LWJGL 2's OpenAL (1.6 to 1.12, and the old ones before them).
 *
 * Every resource reload makes those versions start a new SoundSystem on a
 * thread of its own, and each one opens OpenAL. LWJGL 2 allows one OpenAL
 * context at a time and throws if a second is asked for. When two reloads come
 * close together – Risugami's ModLoader reloads resources while the game's own
 * first reload is still starting the sound – the second SoundSystem dies on
 * "Only one OpenAL context may be instantiated at any one time", the game keeps
 * that one, and there is no sound at all until it is restarted.
 *
 * Loaded as a Java agent, this changes one thing: inside SoundSystem's
 * LibraryLWJGLOpenAL, "AL.create()" becomes "AL.create() unless OpenAL is
 * already open". The context is the same global one either way, so the second
 * SoundSystem simply plays through it. Nothing else is touched (see Redirect).
 *
 *   java -javaagent:playrax-legacy-launch.jar …   (see Agent)
 *
 * Part of Playrax's Minecraft: Java Edition extension, GPL-3.0-or-later.
 */
package org.playrax.legacy;

import java.lang.instrument.Instrumentation;

public final class SoundFix {
    private SoundFix() {
    }

    /** What the patched class calls instead of {@code AL.create()}. */
    public static synchronized void create() throws Exception {
        if (!org.lwjgl.openal.AL.isCreated()) {
            org.lwjgl.openal.AL.create();
        }
    }

    static void install(Instrumentation instrumentation) {
        new Redirect("paulscode/sound/libraries/LibraryLWJGLOpenAL", "org/lwjgl/openal/AL", "create", "()V", SoundFix.class)
                .install(instrumentation);
    }
}
