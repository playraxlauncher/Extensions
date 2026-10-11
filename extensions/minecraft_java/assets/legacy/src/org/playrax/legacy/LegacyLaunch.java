/*
 * Starts Minecraft versions older than 1.6 without launchwrapper.
 *
 * Risugami's ModLoader works out where Minecraft's jar is from where its own
 * class was loaded, and under launchwrapper that is a "jar:" URL it cannot
 * turn into a file – so it dies on start. Loaded straight from the class
 * path, as the old launcher did, it works. Those versions also take their
 * game folder from a static File field rather than from an argument, so it is
 * set here before the game's main method runs (Prism Launcher's legacy
 * launcher does the same).
 *
 *   java -Dplayrax.gameDir=<instance> -cp <libraries>:<this jar>:<game jar>
 *        org.playrax.legacy.LegacyLaunch net.minecraft.client.Minecraft <user> <session>
 *
 * The same jar is the Java agent in SoundFix.java. Built with:
 *   javac --release 8 -cp lwjgl-2.9.0.jar -d classes src/org/playrax/legacy/*.java
 *   printf 'Premain-Class: org.playrax.legacy.SoundFix\n' > manifest.txt
 *   jar --create --file playrax-legacy-launch.jar --manifest manifest.txt -C classes .
 *
 * Part of Playrax's Minecraft: Java Edition extension, GPL-3.0-or-later.
 */
package org.playrax.legacy;

import java.io.File;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.util.Arrays;

public final class LegacyLaunch {
    private LegacyLaunch() {
    }

    public static void main(String[] args) throws Throwable {
        String mainClass = args.length > 0 ? args[0] : "net.minecraft.client.Minecraft";
        String[] rest = args.length > 0 ? Arrays.copyOfRange(args, 1, args.length) : new String[0];
        File gameDir = new File(System.getProperty("playrax.gameDir", ".")).getAbsoluteFile();
        gameDir.mkdirs();
        try {
            Class<?> minecraft = Class.forName("net.minecraft.client.Minecraft");
            for (Field field : minecraft.getDeclaredFields()) {
                if (field.getType() == File.class && Modifier.isStatic(field.getModifiers())) {
                    field.setAccessible(true);
                    field.set(null, gameDir);
                    break;
                }
            }
        } catch (ClassNotFoundException e) {
            System.err.println("[Playrax] net.minecraft.client.Minecraft not found; the game folder is left alone");
        }
        Method main = Class.forName(mainClass).getMethod("main", String[].class);
        main.invoke(null, (Object) rest);
    }
}
