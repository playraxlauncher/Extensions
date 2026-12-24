/*
 * Points one method call of a class somewhere else.
 *
 * Only the constant pool is touched: the reference to a static method gets
 * another class as its owner, which has a method of the same name and shape.
 * No instruction moves, and nothing else in the class is looked at.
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
import java.security.ProtectionDomain;

final class Redirect implements ClassFileTransformer {
    private final String target;
    private final String owner;
    private final String name;
    private final String shape;
    private final String to;

    /** In the class {@code target}, or in the game's own if that is null, {@code owner.name(shape)} becomes {@code to.name(shape)}. */
    Redirect(String target, String owner, String name, String shape, Class<?> to) {
        this.target = target;
        this.owner = owner;
        this.name = name;
        this.shape = shape;
        this.to = to.getName().replace('.', '/');
    }

    void install(Instrumentation instrumentation) {
        instrumentation.addTransformer(this);
    }

    @Override
    public byte[] transform(ClassLoader loader, String className, Class<?> redefined, ProtectionDomain domain,
                            byte[] bytes) {
        if (target != null ? !target.equals(className) : className == null || className.startsWith("org/lwjgl/")
                || className.startsWith("org/playrax/") || className.startsWith("java") || !mentions(bytes, name)) {
            return null;
        }
        try {
            return patch(bytes);
        } catch (Throwable t) {
            System.err.println("[Playrax] could not patch " + className + ": " + t);
            return null;
        }
    }

    /** Whether a word is anywhere in a class. Nearly all are done with after this. */
    private static boolean mentions(byte[] bytes, String word) {
        int last = bytes.length - word.length();
        for (int i = 0; i <= last; i++) {
            int n = 0;
            while (n < word.length() && bytes[i + n] == word.charAt(n)) {
                n++;
            }
            if (n == word.length()) {
                return true;
            }
        }
        return false;
    }

    byte[] patch(byte[] bytes) throws IOException {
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
        int ownerClass = 0;
        for (int i = 1; i < count; i++) {
            if (tag[i] == 7 && owner.equals(utf8(bytes, at, u2(bytes, at[i] + 1)))) {
                ownerClass = i;
            }
        }
        if (ownerClass == 0) {
            return null;
        }
        byte[] out = bytes.clone();
        int self = count + 1;              // the new Class constant; count is its name
        boolean changed = false;
        for (int i = 1; i < count; i++) {
            if (tag[i] != 10 || u2(bytes, at[i] + 1) != ownerClass) {
                continue;
            }
            int nat = at[u2(bytes, at[i] + 3)];
            if (name.equals(utf8(bytes, at, u2(bytes, nat + 1))) && shape.equals(utf8(bytes, at, u2(bytes, nat + 3)))) {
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
        data.writeUTF(to);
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
            return new DataInputStream(new ByteArrayInputStream(b, p + 1, b.length - p - 1)).readUTF();
        } catch (IOException e) {
            return "";
        }
    }
}
