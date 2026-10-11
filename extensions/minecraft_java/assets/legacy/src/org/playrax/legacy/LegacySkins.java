/*
 * Offline skins for Minecraft before 1.7.6.
 *
 * Those versions fetch a player's skin from a fixed address with the name on
 * the end – http://www.minecraft.net/skin/ (Classic to Alpha),
 * http://s3.amazonaws.com/MinecraftSkins/ (Beta to 1.2.5) and
 * http://skins.minecraft.net/MinecraftSkins/ (1.3 to 1.7.5) – none of which
 * knows an offline player. This rewrites those addresses, wherever a class
 * holds one as a string constant, to the skin server Playrax runs on
 * 127.0.0.1 for the launch; capes go to an address there that has none, so
 * the game does not wait on servers that are gone.
 *
 * Only string constants are changed, and only these: the class's constant
 * pool is rewritten with the new text, and no instruction moves.
 *
 * Part of Playrax's Minecraft: Java Edition extension, GPL-3.0-or-later.
 */
package org.playrax.legacy;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.nio.charset.StandardCharsets;
import java.security.ProtectionDomain;

public final class LegacySkins {
    static final String[][] SKINS = {
        {"http://www.minecraft.net/skin/", "skins/"},
        {"http://s3.amazonaws.com/MinecraftSkins/", "skins/"},
        {"http://skins.minecraft.net/MinecraftSkins/", "skins/"},
        {"http://s3.amazonaws.com/MinecraftCloaks/", "capes/"},
        {"http://skins.minecraft.net/MinecraftCloaks/", "capes/"},
    };
    private static final byte[] MARK = "http://".getBytes(StandardCharsets.US_ASCII);

    private LegacySkins() {
    }

    static void install(Instrumentation instrumentation, final String root) {
        instrumentation.addTransformer(new ClassFileTransformer() {
            @Override
            public byte[] transform(ClassLoader loader, String name, Class<?> redefined, ProtectionDomain domain,
                                    byte[] bytes) {
                if (name == null || name.startsWith("java/") || name.startsWith("sun/")
                        || name.startsWith("jdk/") || name.startsWith("org/playrax/") || !contains(bytes, MARK)) {
                    return null;
                }
                try {
                    return rewrite(bytes, root);
                } catch (Throwable t) {
                    System.err.println("[Playrax] could not rewrite the skin addresses in " + name + ": " + t);
                    return null;
                }
            }
        });
    }

    /** {@code bytes} with every old skin address replaced, or {@code null} when it has none. */
    static byte[] rewrite(byte[] bytes, String root) throws IOException {
        int count = u2(bytes, 8);
        ByteArrayOutputStream pool = new ByteArrayOutputStream(bytes.length);
        DataOutputStream out = new DataOutputStream(pool);
        boolean changed = false;
        int p = 10;
        for (int i = 1; i < count; i++) {
            int tag = bytes[p] & 0xff;
            int start = p;
            switch (tag) {
                case 1: {
                    int length = u2(bytes, p + 1);
                    p += 3 + length;
                    String text = new DataInputStream(new ByteArrayInputStream(bytes, start + 1, length + 2)).readUTF();
                    String replaced = replace(text, root);
                    if (replaced != null) {
                        out.writeByte(1);
                        out.writeUTF(replaced);
                        changed = true;
                        continue;
                    }
                    break;
                }
                case 3: case 4: p += 5; break;
                case 5: case 6: p += 9; i++; break;
                case 7: case 8: case 16: case 19: case 20: p += 3; break;
                case 15: p += 4; break;
                case 9: case 10: case 11: case 12: case 17: case 18: p += 5; break;
                default: throw new IOException("unknown constant tag " + tag);
            }
            out.write(bytes, start, p - start);
        }
        if (!changed) {
            return null;
        }
        out.flush();
        ByteArrayOutputStream result = new ByteArrayOutputStream(bytes.length + 64);
        result.write(bytes, 0, 10);
        pool.writeTo(result);
        result.write(bytes, p, bytes.length - p);
        return result.toByteArray();
    }

    static String replace(String text, String root) {
        for (String[] pair : SKINS) {
            if (text.startsWith(pair[0])) {
                return root + pair[1] + text.substring(pair[0].length());
            }
        }
        return null;
    }

    private static boolean contains(byte[] haystack, byte[] needle) {
        outer:
        for (int i = 0; i + needle.length <= haystack.length; i++) {
            for (int j = 0; j < needle.length; j++) {
                if (haystack[i + j] != needle[j]) {
                    continue outer;
                }
            }
            return true;
        }
        return false;
    }

    private static int u2(byte[] b, int p) {
        return ((b[p] & 0xff) << 8) | (b[p + 1] & 0xff);
    }
}
