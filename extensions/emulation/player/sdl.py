"""Sound and controllers, through SDL 3 where there is one.

Without it a game is silent and is played with the keyboard, and the player
says so.
"""

from __future__ import annotations

import ctypes as C
import os

INIT_AUDIO, INIT_JOYSTICK, INIT_GAMEPAD = 0x10, 0x200, 0x2000
S16 = 0x8010
DEFAULT_PLAYBACK = 0xFFFFFFFF
#: ``SDL_GamepadButton`` and ``SDL_GamepadAxis``, in their order.
BUTTONS = ("south", "east", "west", "north", "view", "guide", "menu", "l3", "r3", "l1", "r1", "up", "down", "left", "right")
AXES = ("lx", "ly", "rx", "ry", "l2", "r2")


class AudioSpec(C.Structure):
    _fields_ = [("format", C.c_int), ("channels", C.c_int), ("freq", C.c_int)]


def load():
    if os.environ.get("PLAYRAX_SDL", "").strip() == "0":
        return None
    for name in ("libSDL3.so.0", "libSDL3.so"):
        try:
            sdl = C.CDLL(name)
            break
        except OSError:
            continue
    else:
        return None
    try:
        for name, result, *takes in (
                ("SDL_InitSubSystem", C.c_bool, C.c_uint32), ("SDL_Quit", None), ("SDL_SetHint", C.c_bool, C.c_char_p, C.c_char_p), ("SDL_GetError", C.c_char_p),
                ("SDL_PumpEvents", None), ("SDL_UpdateGamepads", None), ("SDL_GetGamepads", C.POINTER(C.c_uint32), C.POINTER(C.c_int)), ("SDL_free", None, C.c_void_p),
                ("SDL_OpenGamepad", C.c_void_p, C.c_uint32), ("SDL_CloseGamepad", None, C.c_void_p), ("SDL_GetGamepadButton", C.c_bool, C.c_void_p, C.c_int),
                ("SDL_GetGamepadAxis", C.c_int16, C.c_void_p, C.c_int), ("SDL_RumbleGamepad", C.c_bool, C.c_void_p, C.c_uint16, C.c_uint16, C.c_uint32),
                ("SDL_OpenAudioDeviceStream", C.c_void_p, C.c_uint32, C.POINTER(AudioSpec), C.c_void_p, C.c_void_p),
                ("SDL_ResumeAudioStreamDevice", C.c_bool, C.c_void_p), ("SDL_PauseAudioStreamDevice", C.c_bool, C.c_void_p),
                ("SDL_PutAudioStreamData", C.c_bool, C.c_void_p, C.c_char_p, C.c_int), ("SDL_GetAudioStreamQueued", C.c_int, C.c_void_p),
                ("SDL_ClearAudioStream", C.c_bool, C.c_void_p), ("SDL_DestroyAudioStream", None, C.c_void_p)):
            fn = getattr(sdl, name)
            fn.restype, fn.argtypes = result, takes
    except AttributeError:                                  # one that is older than what is asked of it
        return None
    for name, value in (("SDL_NO_SIGNAL_HANDLERS", "1"), ("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1"), ("SDL_JOYSTICK_HIDAPI_STEAM", "0"),
                        ("SDL_JOYSTICK_HIDAPI_WII", "0"), ("SDL_APP_NAME", "Playrax"), ("SDL_AUDIO_DEVICE_STREAM_NAME", "Playrax")):
        if name not in os.environ:
            sdl.SDL_SetHint(name.encode(), value.encode())
    return sdl


class Sound:
    """What the core plays. ``waiting()`` says how much of it has not been heard yet, which is what the game is paced by."""

    def __init__(self, sdl, rate: float):
        self.sdl, self.stream = sdl, None
        self.rate = max(8000, int(round(rate or 48000)))
        if sdl is None or not sdl.SDL_InitSubSystem(INIT_AUDIO):
            return
        spec = AudioSpec(S16, 2, self.rate)
        self.stream = sdl.SDL_OpenAudioDeviceStream(DEFAULT_PLAYBACK, C.byref(spec), None, None)
        if self.stream:
            sdl.SDL_ResumeAudioStreamDevice(self.stream)

    def play(self, data: bytes) -> None:
        if self.stream and self.waiting() < 0.25:            # further behind than this it is only in the way
            self.sdl.SDL_PutAudioStreamData(self.stream, data, len(data))

    def waiting(self) -> float:
        """In seconds."""
        return self.sdl.SDL_GetAudioStreamQueued(self.stream) / (self.rate * 4) if self.stream else 0.0

    def pause(self, on: bool) -> None:
        if not self.stream:
            return
        if on:
            self.sdl.SDL_PauseAudioStreamDevice(self.stream)
        else:
            self.sdl.SDL_ClearAudioStream(self.stream)
            self.sdl.SDL_ResumeAudioStreamDevice(self.stream)

    def close(self) -> None:
        if self.stream:
            self.sdl.SDL_DestroyAudioStream(self.stream)
            self.stream = None


class Pads:
    """The controllers there are, in the order they came: the first is player one."""

    def __init__(self, sdl):
        self.sdl = sdl
        self.open: list[tuple[int, int]] = []               # (SDL's number, the pad)
        self._shaking: dict[int, list[int]] = {}             # port: [the heavy motor, the light one]
        if sdl is not None and not sdl.SDL_InitSubSystem(INIT_JOYSTICK | INIT_GAMEPAD):
            self.sdl = None
        self._looked = 0

    def look(self) -> None:
        """Who has come and gone."""
        sdl = self.sdl
        if sdl is None:
            return
        count = C.c_int()
        found = sdl.SDL_GetGamepads(C.byref(count))
        there = [found[i] for i in range(count.value)] if found else []
        if found:
            sdl.SDL_free(found)
        for number, pad in [p for p in self.open if p[0] not in there]:
            sdl.SDL_CloseGamepad(pad)
            self.open.remove((number, pad))
        have = {n for n, _ in self.open}
        for number in there:
            if number not in have and (pad := sdl.SDL_OpenGamepad(number)):
                self.open.append((number, pad))

    def read(self) -> list[tuple[set[str], dict[str, float]]]:
        """``(buttons held, where the sticks and triggers are)`` of every controller."""
        sdl = self.sdl
        if sdl is None:
            return []
        self._looked -= 1
        if self._looked <= 0:
            self._looked = 90
            sdl.SDL_PumpEvents()
            self.look()
        sdl.SDL_UpdateGamepads()
        out = []
        for _number, pad in self.open:
            held = {name for i, name in enumerate(BUTTONS) if sdl.SDL_GetGamepadButton(pad, i)}
            sticks = {name: max(-1.0, sdl.SDL_GetGamepadAxis(pad, i) / 32767) for i, name in enumerate(AXES)}
            out.append((held, sticks))
        return out

    def rumble(self, port: int, strong: bool, strength: int) -> bool:
        if self.sdl is None or port >= len(self.open):
            return False
        motors = self._shaking.setdefault(port, [0, 0])
        motors[0 if strong else 1] = strength
        return bool(self.sdl.SDL_RumbleGamepad(self.open[port][1], *motors, 1000 if any(motors) else 0))

    def close(self) -> None:
        for _number, pad in self.open:
            self.sdl.SDL_CloseGamepad(pad)
        self.open = []
