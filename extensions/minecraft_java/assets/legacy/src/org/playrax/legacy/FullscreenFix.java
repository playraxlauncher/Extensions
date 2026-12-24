/*
 * Makes fullscreen work in Minecraft 1.12.2 and older on a Wayland desktop.
 *
 * LWJGL 2 closes its window and opens another one to change to fullscreen, and
 * writes on the new one that it is a fullscreen window before showing it.
 * Desktops on X11 read that. Several on Wayland, where the game runs through
 * Xwayland, do not: the window is laid out like any other, while the game
 * already draws for the whole screen. What is seen is cut off at the right and
 * below, and the mouse presses beside what it points at.
 *
 * A window that is there can ask, though, and that is what everything newer
 * does: a message to the desktop, "_NET_WM_STATE: add fullscreen". So the one
 * call that shows the window is taken over here. The window is shown as before,
 * and if it is meant to be fullscreen the message is sent after it, again for a
 * moment until the window has the size it was made for: a desktop that has not
 * noticed the new window yet lets the first one fall. After that it is left
 * alone, so that somebody can still take it out of fullscreen on their desktop.
 *
 * The other thing is which screen. The game asks how large the desktop is and is
 * told of the first screen, or the largest, wherever its window may be. On
 * another one of another size it draws a picture that does not fit. So that
 * question is answered here with the screen the window is on.
 *
 * Everything is done with what LWJGL brings itself, mostly by reflection,
 * because little of it is public. Whatever goes wrong in here, the game goes on as without it.
 *
 * Part of Playrax's Minecraft: Java Edition extension, GPL-3.0-or-later.
 */
package org.playrax.legacy;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.lang.instrument.Instrumentation;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.lwjgl.opengl.Display;
import org.lwjgl.opengl.DisplayMode;
import org.lwjgl.opengl.XRandR;

public final class FullscreenFix {
    private static final String LINUX = "org.lwjgl.opengl.LinuxDisplay";
    private static final int NETWM = 2;                     // LinuxDisplay.FULLSCREEN_NETWM
    private static final int CLIENT_MESSAGE = 33;
    private static final long TO_THE_DESKTOP = 0x180000L;   // SubstructureNotifyMask | SubstructureRedirectMask
    /** {@code DP-3 connected primary 1920x1080+0+0 …}, a line for each screen there is. */
    private static final Pattern SCREEN = Pattern.compile("^(\\S+) connected (?:primary )?(\\d+)x(\\d+)\\+(\\d+)\\+(\\d+)");
    private static final int TRIES = 25;
    private static final long PAUSE = 80L;

    private FullscreenFix() {
    }

    static void install(Instrumentation instrumentation) {
        new Redirect(LINUX.replace('.', '/'), LINUX.replace('.', '/'), "mapRaised", "(JJ)V", FullscreenFix.class)
                .install(instrumentation);
        new Redirect(null, "org/lwjgl/opengl/Display", "getDesktopDisplayMode", "()Lorg/lwjgl/opengl/DisplayMode;", FullscreenFix.class)
                .install(instrumentation);
    }

    /** What the game calls instead of LWJGL's method of this name, to find out what fullscreen is. */
    public static DisplayMode getDesktopDisplayMode() {
        DisplayMode usual = Display.getDesktopDisplayMode();
        try {
            if (Display.isCreated() && !Display.isFullscreen()) {
                DisplayMode here = here(usual);
                return here != null ? here : usual;
            }
        } catch (Throwable t) {
            System.err.println("[Playrax] the screen the game is on could not be found: " + t);
        }
        return usual;
    }

    /** The size of the screen that has the middle of the window. LWJGL's own idea of its first screen is moved there too. */
    private static DisplayMode here(DisplayMode usual) throws Exception {
        int x = Display.getX() + Display.getWidth() / 2;
        int y = Display.getY() + Display.getHeight() / 2;
        // Asked anew, as LWJGL does it: what it remembers is only the first screen after it has been in fullscreen.
        Process asked = Runtime.getRuntime().exec(new String[] {"xrandr", "-q"});
        BufferedReader lines = new BufferedReader(new InputStreamReader(asked.getInputStream()));
        DisplayMode found = null;
        for (String line = lines.readLine(); line != null; line = lines.readLine()) {
            Matcher screen = SCREEN.matcher(line);
            if (found != null || !screen.find()) {
                continue;
            }
            int width = Integer.parseInt(screen.group(2));
            int height = Integer.parseInt(screen.group(3));
            int left = Integer.parseInt(screen.group(4));
            int top = Integer.parseInt(screen.group(5));
            if (x < left || y < top || x >= left + width || y >= top + height) {
                continue;
            }
            try {
                Field first = XRandR.class.getDeclaredField("primaryScreenIdentifier");
                first.setAccessible(true);
                first.set(null, screen.group(1));
            } catch (NoSuchFieldException e) {
                // LWJGL 2.9.0, of Minecraft 1.6 and before, leaves where the window goes to the desktop.
            }
            found = usual;
            if (width != usual.getWidth() || height != usual.getHeight()) {
                Constructor<DisplayMode> make = DisplayMode.class.getDeclaredConstructor(int.class, int.class, int.class, int.class);
                make.setAccessible(true);
                found = make.newInstance(width, height, usual.getBitsPerPixel(), usual.getFrequency());
            }
        }
        return found;
    }

    /** What LinuxDisplay calls instead of its own method of this name. */
    public static void mapRaised(final long display, final long window) throws Exception {
        final Class<?> linux = Class.forName(LINUX);
        call(linux, "mapRaised", new Class<?>[] {long.class, long.class}, display, window);
        try {
            if (number(linux, "current_window_mode", null) != NETWM) {
                return;
            }
            Object implementation = call(Display.class, "getImplementation", new Class<?>[0]);
            final long width = number(linux, "window_width", implementation);
            final long height = number(linux, "window_height", implementation);
            ask(linux, display, window);
            Thread after = new Thread("Playrax fullscreen") {
                @Override
                public void run() {
                    follow(linux, display, window, width, height);
                }
            };
            after.setDaemon(true);
            after.start();
        } catch (Throwable t) {
            System.err.println("[Playrax] fullscreen could not be asked for: " + t);
        }
    }

    /** Ask again until the window is as large as it was made to be. */
    private static void follow(Class<?> linux, long display, long window, long width, long height) {
        Class<?>[] both = {long.class, long.class};
        int right = 0;
        try {
            Field lock = Class.forName("org.lwjgl.opengl.GlobalLock").getDeclaredField("lock");
            lock.setAccessible(true);
            for (int i = 0; i < TRIES && right < 3; i++) {
                Thread.sleep(PAUSE);
                synchronized (lock.get(null)) {             // LWJGL holds it whenever it does anything with its window
                    if (number(linux, "current_window", null) != window || number(linux, "current_window_mode", null) != NETWM) {
                        return;                             // closed, or changed back already
                    }
                    long w = ((Number) call(linux, "nGetWidth", both, display, window)).longValue();
                    long h = ((Number) call(linux, "nGetHeight", both, display, window)).longValue();
                    if (w == width && h == height) {
                        right++;
                    } else {
                        right = 0;
                        ask(linux, display, window);
                    }
                }
            }
        } catch (Throwable t) {
            System.err.println("[Playrax] fullscreen could not be followed: " + t);
        }
    }

    /** One XClientMessageEvent, laid out by hand: {@code _NET_WM_STATE, add, _NET_WM_STATE_FULLSCREEN}. */
    private static void ask(Class<?> linux, long display, long window) throws Exception {
        Class<?> kind = Class.forName("org.lwjgl.opengl.LinuxEvent");
        Constructor<?> make = kind.getDeclaredConstructor();
        make.setAccessible(true);
        Object event = make.newInstance();
        Field field = kind.getDeclaredField("event_buffer");
        field.setAccessible(true);
        ByteBuffer raw = ((ByteBuffer) field.get(event)).duplicate().order(ByteOrder.nativeOrder());
        for (int i = 0; i < raw.capacity(); i++) {
            raw.put(i, (byte) 0);
        }
        boolean wide = is64();
        int word = wide ? 8 : 4;
        // int type, long serial, Bool send_event, Display*, Window, Atom, int format, long[5]
        raw.putInt(0, CLIENT_MESSAGE);
        put(raw, wide, 4 * word, window);
        put(raw, wide, 5 * word, atom(linux, display, "_NET_WM_STATE"));
        raw.putInt(6 * word, 32);
        put(raw, wide, 7 * word, 1);                        // add, and not take away
        put(raw, wide, 8 * word, atom(linux, display, "_NET_WM_STATE_FULLSCREEN"));
        put(raw, wide, 10 * word, 1);                       // from an ordinary application
        long root = ((Number) call(linux, "getRootWindow", new Class<?>[] {long.class, int.class}, display,
                ((Number) call(linux, "getDefaultScreen", new Class<?>[0])).intValue())).longValue();
        Method send = kind.getDeclaredMethod("sendEvent", long.class, long.class, boolean.class, long.class);
        send.setAccessible(true);
        send.invoke(event, display, root, false, TO_THE_DESKTOP);
        // Told to go now: LWJGL looks for events with every frame, which sends what is waiting.
        Method pending = kind.getDeclaredMethod("getPending", long.class);
        pending.setAccessible(true);
        pending.invoke(null, display);
    }

    private static void put(ByteBuffer raw, boolean wide, int at, long value) {
        if (wide) {
            raw.putLong(at, value);
        } else {
            raw.putInt(at, (int) value);
        }
    }

    private static boolean is64() {
        String said = System.getProperty("sun.arch.data.model", "");
        return said.equals("64") || (!said.equals("32") && System.getProperty("os.arch", "").contains("64"));
    }

    private static long atom(Class<?> linux, long display, String name) throws Exception {
        return ((Number) call(linux, "nInternAtom", new Class<?>[] {long.class, String.class, boolean.class}, display, name,
                false)).longValue();
    }

    private static Object call(Class<?> where, String name, Class<?>[] shape, Object... with) throws Exception {
        Method method = where.getDeclaredMethod(name, shape);
        method.setAccessible(true);
        return method.invoke(null, with);
    }

    private static long number(Class<?> where, String name, Object of) throws Exception {
        Field field = where.getDeclaredField(name);
        field.setAccessible(true);
        return ((Number) field.get(of)).longValue();
    }
}
