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
 * SoundSystem simply plays through it. Nothing else is touched – the class is
 * patched by pointing one method reference somewhere else, so no instruction
 * moves and no other class is looked at.
 *
 *   java -javaagent:playrax-legacy-launch.jar …
 *
 * Part of Playrax's Minecraft: Java Edition extension, GPL-3.0-or-later.
 */
package org.playrax.legacy;

import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.security.ProtectionDomain;

public final class SoundFix {
    private static final String TARGET = "paulscode/sound/libraries/LibraryLWJGLOpenAL";
    private static final String AL = "org/lwjgl/openal/AL";
    private static final String SELF = "org/playrax/legacy/SoundFix";

    private SoundFix() {
    }

    /** What the patched class calls instead of {@code AL.create()}. */
    public static synchronized void create() throws Exception {
        if (!org.lwjgl.openal.AL.isCreated()) {
            org.lwjgl.openal.AL.create();
        }
    }

    public static void premain(String args, Instrumentation instrumentation) {
        instrumentation.addTransformer(new ClassFileTransformer() {
            @Override
            public byte[] transform(ClassLoader loader, String name, Class<?> redefined, ProtectionDomain domain,
                                    byte[] bytes) {
                if (!TARGET.equals(name)) {
                    return null;
                }
                try {
                    return patch(bytes);
                } catch (Throwable t) {
                    System.err.println("[Playrax] could not patch " + name + ": " + t);
                    return null;
                }
            }
        });
    }

    /** {@code bytes} with every {@code AL.create()V} reference pointed at {@link #create()}. */
    static byte[] patch(byte[] bytes) throws IOException {
        int count = u2(bytes, 8);
        int[] at = new int[count];
        int[] tag = new int[count];
        int p = 10;
        for (int i = 1; i < count; i++) {
            at[i] = p;
            tag[i] = bytes[p] & 0xff;
            switch (tag[i]) {
                case 1: p += 3 + u2(bytes, p + 1); break;
                case 3: case 4: p += 5; break;
                case 5: case 6: p += 9; i++; break;
                case 7: case 8: case 16: case 19: case 20: p += 3; break;
                case 15: p += 4; break;
                case 9: case 10: case 11: case 12: case 17: case 18: p += 5; break;
                default: throw new IOException("unknown constant tag " + tag[i]);
            }
        }
        int alClass = 0;
        for (int i = 1; i < count; i++) {
            if (tag[i] == 7 && AL.equals(utf8(bytes, at, u2(bytes, at[i] + 1)))) {
                alClass = i;
            }
        }
        if (alClass == 0) {
            return null;
        }
        byte[] out = bytes.clone();
        int self = count + 1;              // the new Class constant; count is its name
        boolean changed = false;
        for (int i = 1; i < count; i++) {
            if (tag[i] != 10 || u2(bytes, at[i] + 1) != alClass) {
                continue;
            }
            int nat = at[u2(bytes, at[i] + 3)];
            if ("create".equals(utf8(bytes, at, u2(bytes, nat + 1)))
                    && "()V".equals(utf8(bytes, at, u2(bytes, nat + 3)))) {
                out[at[i] + 1] = (byte) (self >> 8);
                out[at[i] + 2] = (byte) self;
                changed = true;
            }
        }
        if (!changed) {
            return null;
        }
        ByteArrayOutputStream result = new ByteArrayOutputStream(bytes.length + 64);
        DataOutputStream data = new DataOutputStream(result);
        data.write(out, 0, 8);
        data.writeShort(count + 2);
        data.write(out, 10, p - 10);
        data.writeByte(1);
        data.writeUTF(SELF);
        data.writeByte(7);
        data.writeShort(count);
        data.write(out, p, out.length - p);
        data.flush();
        return result.toByteArray();
    }

    private static int u2(byte[] b, int p) {
        return ((b[p] & 0xff) << 8) | (b[p + 1] & 0xff);
    }

    private static String utf8(byte[] b, int[] at, int index) {
        int p = at[index];
        if ((b[p] & 0xff) != 1) {
            return "";
        }
        try {
            return new java.io.DataInputStream(new java.io.ByteArrayInputStream(b, p + 1, b.length - p - 1)).readUTF();
        } catch (IOException e) {
            return "";
        }
    }
}
