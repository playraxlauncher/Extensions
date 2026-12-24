/*
 * The Java agent in playrax-legacy-launch.jar.
 *
 *   -javaagent:playrax-legacy-launch.jar                     the sound fix (SoundFix)
 *   -javaagent:playrax-legacy-launch.jar=skins=<address>     and offline skins for old versions (LegacySkins)
 *   -javaagent:playrax-legacy-launch.jar=fullscreen          and fullscreen on a Wayland desktop (FullscreenFix)
 *
 * Several are written with commas between them.
 *
 * Part of Playrax's Minecraft: Java Edition extension, GPL-3.0-or-later.
 */
package org.playrax.legacy;

import java.lang.instrument.Instrumentation;

public final class Agent {
    private Agent() {
    }

    public static void premain(String args, Instrumentation instrumentation) {
        SoundFix.install(instrumentation);
        if (args != null) {
            for (String part : args.split(",")) {
                if (part.startsWith("skins=") && part.length() > 6) {
                    LegacySkins.install(instrumentation, part.substring(6));
                } else if (part.equals("fullscreen")) {
                    FullscreenFix.install(instrumentation);
                }
            }
        }
    }
}
