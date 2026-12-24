"""Turning an instance into a ready-to-run command line."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shlex
import shutil
import subprocess
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from playrax.api import __playrax__
from playrax.api.run import discrete_gpu_env, split_command

from . import install as I, java as J, net, versions as V
from .instances import Instance

log = logging.getLogger("playrax.ext.minecraft_java")

LAUNCHER_NAME = "Playrax"
LAUNCHER_VERSION = __playrax__


@dataclass
class LaunchSpec:
    cmd: list[str]
    env: dict[str, str | None]
    cwd: str
    java: J.JavaInstall | None
    version_id: str
    post_exit: str = ""
    variables: dict[str, str] = field(default_factory=dict)
    #: Files made for this start alone, to be gone once it is over.
    leftovers: list[Path] = field(default_factory=list)


def offline_uuid(name: str) -> str:
    """Same UUID the vanilla server uses for offline players (``OfflinePlayer:<name>``, UUID v3)."""
    digest = bytearray(hashlib.md5(f"OfflinePlayer:{name}".encode("utf-8")).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(digest)))


def sign_in(inst: Instance, gsettings: dict, progress: net.Progress | None = None) -> dict:
    """``{name, uuid, token, session, xuid, type}`` for the account ``inst`` plays as.

    Offline it is the name the player picked and the UUID a vanilla server
    gives that name; with a Microsoft account it is that account's profile and
    a game token renewed if needed (see :func:`accounts.for_launch`).
    """
    from . import accounts as A
    chosen = A.choice(inst.config, gsettings)
    if chosen == A.OFFLINE:
        name = inst.username(gsettings)
        return {"name": name, "uuid": offline_uuid(name).replace("-", ""), "token": "0", "session": "0",
                "xuid": "0", "type": "legacy"}
    try:
        account = A.for_launch(chosen, progress)
    except A.NeedsSignIn as exc:
        raise RuntimeError(f"{exc}\n\nSign in again under Settings → Minecraft → Account, or set this "
                           "instance to play offline.") from exc
    raw = str(account["id"]).replace("-", "")
    token = str(account.get("token") or "0")
    return {"name": str(account.get("name") or "Player"), "uuid": raw, "token": token,
            "session": f"token:{token}:{raw}", "xuid": str(account.get("xuid") or "0"), "type": "msa"}


def _subst(args: list[str], values: dict[str, str]) -> list[str]:
    out = []
    for arg in args:
        for key, value in values.items():
            if key in arg:
                arg = arg.replace(key, value)
        out.append(arg)
    return out


def _shell() -> str:
    """bash where there is one; some distributions only have a POSIX sh."""
    return shutil.which("bash") or "/bin/sh"


def _run_hook(command: str, variables: dict[str, str], cwd: Path) -> None:
    if not command.strip():
        return
    env = dict(os.environ)
    env.update(variables)
    proc = subprocess.run([_shell(), "-c", command], cwd=str(cwd), env=env, capture_output=True, text=True,
                          timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(f"The pre-launch command failed (exit {proc.returncode}):\n"
                           + "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-8:]))


def uses_paulscode_openal(merged: dict) -> bool:
    """Whether the game plays sound through Paul Lamb's SoundSystem on LWJGL 2's OpenAL (1.12.2 and older).

    Those get the sound fix in ``assets/legacy`` (``SoundFix``): without it a
    second resource reload while sound is starting – which ModLoader causes on
    1.6 – leaves the game silent.
    """
    return any(str(lib.get("name", "")).startswith("com.paulscode:librarylwjglopenal:")
               for lib in merged.get("libraries", []))


def uses_lwjgl2(merged: dict) -> bool:
    """LWJGL 2 – Minecraft 1.12.2 and older, and what is built on them."""
    return any(str(lib.get("name", "")).startswith("org.lwjgl.lwjgl:lwjgl:")
               for lib in merged.get("libraries", []))


XRANDR_STANDIN = """#!/bin/sh
# Stand-in for xrandr, written by Playrax because this system has none.
# LWJGL 2 runs "xrandr -q" to learn the screen and crashes if it cannot.
# Shell built-ins only: nothing else is assumed to be installed.
case "$*" in
  *-q*|"") ;;
  *) exit 0 ;;
esac
printf '%s\\n' 'Screen 0: minimum 8 x 8, current {w} x {h}, maximum 32767 x 32767' \\
  'default connected {w}x{h}+0+0 0mm x 0mm' \\
  '   {w}x{h}     60.00*+'
"""


XRANDR_WAYLAND = """#!/bin/sh
# In front of the real xrandr on a Wayland desktop, written by Playrax.
# LWJGL 2 goes fullscreen on the first screen "xrandr -q" names, so the one
# Playrax is on is made the first. Changing the resolution does nothing there.
case "$*" in
  *-q*|"") ;;
  *) exit 0 ;;
esac
{real} -q 2>/dev/null | while IFS= read -r line; do
  case "$line" in
    {name}" connected primary "*) ;;
    {name}" connected "*) line={name}" connected primary ${{line#* connected }}" ;;
    *" connected primary "*) line="${{line%% connected *}} connected ${{line#* connected primary }}" ;;
  esac
  printf '%s\\n' "$line"
done
"""


def xrandr_path(screen: tuple | None, environ: dict | None = None) -> str | None:
    """A folder with an ``xrandr`` to be found before the system's, or ``None`` when that will do.

    LWJGL 2 starts ``xrandr -q`` to list the screens and dies with an
    ``ArrayIndexOutOfBoundsException`` when there is no such program, which
    is the case on plenty of minimal and Wayland-first installations. The
    stand-in describes one screen of the size Playrax's window is on.

    On a Wayland desktop there is another reason: no screen is the first one
    there, so the game takes the largest. ``screen`` is ``(width, height,
    name)`` of the one that is meant.
    """
    environ = os.environ if environ is None else environ
    real = shutil.which("xrandr", path=environ.get("PATH"))
    w, h, name = (*(screen or (1920, 1080)), "")[:3]
    if real and not (name and wayland_reachable(environ)):
        return None
    folder = V.CACHE_DIR / "bin"
    script = folder / "xrandr"
    text = XRANDR_WAYLAND.format(real=shlex.quote(real), name=shlex.quote(str(name))) if real else XRANDR_STANDIN.format(w=int(w), h=int(h))
    try:
        if not script.is_file() or script.read_text() != text:
            folder.mkdir(parents=True, exist_ok=True)
            script.write_text(text)
            script.chmod(0o755)
    except OSError as exc:
        log.warning("could not write the xrandr stand-in: %s", exc)
        return None
    return str(folder)


def with_agent(jvm: list[str], part: str = "") -> None:
    """Have the agent for old versions (``assets/legacy``) loaded, and do ``part`` as well."""
    from . import extra_loaders as XL
    agent = f"-javaagent:{XL.LEGACY_JAR}"
    at = next((i for i, arg in enumerate(jvm) if arg == agent or arg.startswith(agent + "=")), -1)
    if at < 0:
        jvm.insert(2, agent)
        at = 2
    if part:
        jvm[at] += ("," if "=" in jvm[at][len(agent):] else "=") + part


def uses_sdl(merged: dict) -> bool:
    """Minecraft 26.1 and later draw their window with SDL 3 instead of GLFW."""
    return any(str(lib.get("name", "")).startswith("org.lwjgl:lwjgl-sdl:") for lib in merged.get("libraries", []))


def display_mode(inst: Instance, gsettings: dict) -> str:
    """``auto`` | ``wayland`` | ``x11`` – which display server the game talks to."""
    mode = inst.config.get("displayServer") or ""
    if not mode and inst.config.get("waylandX11Compat") is False:
        mode = "wayland"                     # the old switch, turned off by hand
    if not mode:
        mode = gsettings.get("displayServer") or "auto"
    return mode if mode in ("auto", "wayland", "x11") else "auto"


def wayland_reachable(environ) -> bool:
    """Whether ``WAYLAND_DISPLAY`` names a compositor that is actually there.

    A variable left over from another session (or set by a tool) with no
    socket behind it would otherwise send SDL to Wayland, where it refuses
    to start, on what is really an X11 desktop.
    """
    name = str(environ.get("WAYLAND_DISPLAY") or "")
    if not name:
        return False
    if name.startswith("/"):
        return os.path.exists(name)
    runtime = str(environ.get("XDG_RUNTIME_DIR") or "")
    return not runtime or os.path.exists(os.path.join(runtime, name))


def display_env(mode: str, sdl: bool, environ: dict | None = None) -> dict[str, str | None]:
    """Environment that puts the game on the right display server.

    GLFW-era Minecraft has cursor and window bugs on native Wayland, so on
    ``auto`` it goes through XWayland. SDL-era Minecraft (26.1+) is the other
    way round: through XWayland its relative mouse mode breaks under several
    compositors – the cursor is captured but turning the camera does nothing –
    while on native Wayland it uses the relative-pointer protocol and works.
    SDL is told outright, because left to choose it falls back to XWayland
    on its own wherever the compositor lacks the fifo-v1 protocol.
    """
    environ = os.environ if environ is None else environ
    wayland = wayland_reachable(environ)
    x11 = bool(environ.get("DISPLAY"))
    env: dict[str, str | None] = {}
    if not wayland:
        if sdl:
            env["SDL_VIDEO_DRIVER"] = "x11"
        return env
    want_x11 = mode == "x11" or (mode == "auto" and not sdl)
    if want_x11 and x11:
        env["WAYLAND_DISPLAY"] = None            # GLFW and SDL then use XWayland
        if sdl:
            env["SDL_VIDEO_DRIVER"] = "x11"
    elif sdl:
        # Exactly "wayland": SDL 3.4 otherwise drops to XWayland by itself on a
        # compositor without the fifo-v1 protocol – which is the broken mouse.
        env["SDL_VIDEO_DRIVER"] = "wayland"
    return env


def game_arguments(merged: dict, features: dict, width: int = 0, height: int = 0) -> list[str]:
    """The game's own arguments, before the placeholders are filled in.

    Old versions have one ``minecraftArguments`` string; newer ones an
    ``arguments.game`` list. A loader that ships the list on top of an old
    version and restates everything in it (Babric does) means it to replace
    the string – using both would pass every option twice.
    """
    listed = V.expand_args((merged.get("arguments") or {}).get("game", []), features)
    if merged.get("minecraftArguments") and not any("${auth_player_name}" in a for a in listed):
        game = merged["minecraftArguments"].split() + listed
        if features.get("has_custom_resolution"):
            game += ["--width", str(width), "--height", str(height)]
        return game
    # Ornithe's rewritten old versions use the list form but leave out the
    # resolution entries Mojang's own lists carry; any launch with named
    # options takes them. Positional ones (Beta, through Babric) do not.
    if features.get("has_custom_resolution") and "--username" in listed and \
            not any("resolution_width" in a or a == "--width" for a in listed):
        listed = listed + ["--width", str(width), "--height", str(height)]
    return listed


_HARDCODED_NAME = re.compile(rb"Player\d{2,4}")
_name_cache: dict[tuple[str, int], bool] = {}


def ignores_player_name(client: Path) -> bool:
    """Whether this game's own ``main`` throws the player name away for a fixed one.

    Some Alpha builds (a1.2.6 among them) start as a developer's leftover
    "Player524" whatever name they are given, and Mojang's current version
    files start them through that ``main``. Launchwrapper's applet starter
    passes the name properly, so those versions get it.
    """
    try:
        key = (str(client), client.stat().st_size)
    except OSError:
        return False
    if key not in _name_cache:
        try:
            with zipfile.ZipFile(client) as jar:
                data = jar.read("net/minecraft/client/Minecraft.class")
                has_applet = "net/minecraft/client/MinecraftApplet.class" in jar.namelist()
            _name_cache[key] = has_applet and bool(_HARDCODED_NAME.search(data))
        except (OSError, KeyError, zipfile.BadZipFile):
            _name_cache[key] = False
    return _name_cache[key]


def likely_generation(inst: Instance) -> int:
    """The Ornithe mappings generation most of an instance's enabled mods are built for.

    Generation 1 when they are evenly split or say nothing – it is what
    Ornithe's old loader used.
    """
    from . import content as C
    votes = {1: 0, 2: 0}
    for path in C.list_files(inst.game_dir / "mods", C.KINDS["mod"]):
        if path.is_file() and not path.name.endswith(C.DISABLED):
            gen = C.mapping_generation(path)
            if gen in votes:
                votes[gen] += 1
    return 2 if votes[2] > votes[1] else 1


def upgrade_legacy_loader(inst: Instance, progress: net.Progress) -> None:
    """Move an instance off a loader build that can no longer work.

    LiteLoader and Rift instances installed before the installer was fixed are
    reinstalled (:func:`extra_loaders.repair`); a Rift 1.13.2 instance moves
    to the build that actually runs 1.13.2.

    Ornithe instances made before 3.2 run Ornithe's own 2022 loader, which no
    current Ornithe mod loads on. They move to Fabric Loader on generation 1
    of Ornithe's mappings – the generation that old loader used, and so the
    one the mods already in those instances were built for.
    """
    if not inst.version or not V.is_installed(inst.version):
        return
    try:
        data = V.load(inst.version)
    except FileNotFoundError:
        return
    from . import extra_loaders as XL
    if (data.get("playraxLoader") or {}).get("loader") in XL.REVISIONS:
        if not XL.needs_repair(data):
            return
        progress.stage("Repairing the mod loader")
        new_id = XL.repair(inst.version, data, V.base_version(inst.version))
        if new_id and new_id != inst.version:
            inst.set("version", new_id)
        return
    if "ornithemc.loader" not in str(data.get("mainClass", "")):
        return
    from . import loaders as LD
    mc = V.base_version(inst.version)
    generation = likely_generation(inst)
    try:
        options = LD.ornithe_versions(mc, generation)
    except net.DownloadError:
        return                               # another time: being offline is no reason not to play
    if not options:
        return
    progress.stage(f"Updating Ornithe for Minecraft {mc}")
    new_id = LD.install("ornithe", mc, options[0], progress, generation=generation)
    inst.set("loaderBackup", inst.version, save=False)
    inst.set("version", new_id)


def prepare(inst: Instance, gsettings: dict, progress: net.Progress) -> LaunchSpec:
    """Download whatever is missing and build the command (runs on a worker thread)."""
    if not inst.version:
        raise RuntimeError("This instance has no Minecraft version set.")
    s = lambda key: inst.setting(key, gsettings)           # noqa: E731
    width, height = int(s("windowWidth") or 0), int(s("windowHeight") or 0)
    features = {"has_custom_resolution": bool(width and height), "is_demo_user": False}
    workers = int(gsettings.get("downloadWorkers") or 8)

    upgrade_legacy_loader(inst, progress)
    if inst.is_bta:
        from . import bta
        bta.ensure_installed(inst, progress)
    merged = I.install_version(inst.version, progress, features=features, workers=workers)
    args = merged.get("arguments") or {}
    modern = bool(merged.get("_modern_root")) or "-cp" in V.expand_args(args.get("jvm", []), features)

    # ── Java ──
    java: J.JavaInstall | None = None
    custom = s("javaExecutable") if inst.config.get("overrideJava") else ""
    if custom:
        java = J.probe(custom)
        if java is None:
            raise RuntimeError(f"The Java set for this instance does not work: {custom}")
    else:
        java = J.ensure(V.java_major(merged), V.java_component(merged), progress,
                        allow_download=bool(gsettings.get("autoDownloadJava", True)))

    # ── paths & values ──
    game_dir = inst.game_dir
    game_dir.mkdir(parents=True, exist_ok=True)
    libs = I.libraries(merged, features)
    client = I.client_jar(merged)
    classpath = [str(p) for p in libs.classpath if p.suffix in (".jar", ".zip")]
    if str(client) not in classpath:
        classpath.append(str(client))
    if merged.get("playraxLegacyLaunch"):
        from . import extra_loaders as XL
        classpath.insert(0, str(XL.LEGACY_JAR))
    natives = I.natives_dir(inst.version)
    index_id, index = I.asset_index(merged)
    legacy_assets = I.legacy_assets_dir(index_id, index, game_dir)
    auth = sign_in(inst, gsettings, progress)
    values = {
        "${natives_directory}": str(natives),
        "${launcher_name}": LAUNCHER_NAME,
        "${launcher_version}": LAUNCHER_VERSION,
        "${classpath}": os.pathsep.join(classpath),
        "${classpath_separator}": os.pathsep,
        "${library_directory}": str(V.LIBRARIES_DIR),
        "${version_name}": inst.version,
        "${version_type}": str(merged.get("type", "release")),
        "${game_directory}": str(game_dir),
        "${assets_root}": str(V.ASSETS_DIR),
        "${game_assets}": str(legacy_assets or V.ASSETS_DIR),
        "${assets_index_name}": index_id,
        "${auth_player_name}": auth["name"],
        "${auth_uuid}": auth["uuid"],
        "${auth_access_token}": auth["token"],
        "${auth_session}": auth["session"],
        "${auth_xuid}": auth["xuid"],
        "${clientid}": "0",
        "${user_type}": auth["type"],
        "${user_properties}": "{}",
        "${resolution_width}": str(width),
        "${resolution_height}": str(height),
    }

    # ── JVM arguments ──
    jvm: list[str] = []
    min_mem, max_mem = int(s("minMemory") or 512), int(s("maxMemory") or 4096)
    jvm += [f"-Xms{min(min_mem, max_mem)}M", f"-Xmx{max_mem}M"]
    if modern:
        jvm += V.expand_args(args.get("jvm", []), features)
    else:
        jvm += [f"-Djava.library.path={natives}", f"-Dminecraft.launcher.brand={LAUNCHER_NAME}",
                f"-Dminecraft.launcher.version={LAUNCHER_VERSION}"]
        jvm += V.expand_args(args.get("jvm", []), features)
        jvm += ["-cp", "${classpath}"]
    if "-Djava.library.path" not in " ".join(jvm):
        jvm.insert(2, f"-Djava.library.path={natives}")
    logcfg = I.logging_config(merged)
    if logcfg:
        jvm.insert(2, logcfg[0].replace("${path}", str(logcfg[1])))
    if inst.config.get("overrideNativeLibs"):
        if inst.config.get("useSystemGlfw") and inst.config.get("systemGlfwPath"):
            jvm.insert(2, f"-Dorg.lwjgl.glfw.libname={inst.config['systemGlfwPath']}")
        if inst.config.get("useSystemOpenAL") and inst.config.get("systemOpenAlPath"):
            jvm.insert(2, f"-Dorg.lwjgl.openal.libname={inst.config['systemOpenAlPath']}")
        if inst.config.get("useSystemSdl") and inst.config.get("systemSdlPath"):
            jvm.insert(2, f"-Dorg.lwjgl.sdl.libname={inst.config['systemSdlPath']}")
    if merged.get("playraxLegacyLaunch"):
        jvm.insert(2, f"-Dplayrax.gameDir={game_dir}")
    skin_args: list[str] = []
    if auth["type"] == "legacy":
        from . import skins as S
        skin_args = S.launch_arguments(auth["name"], progress)
    if skin_args:
        jvm[2:2] = skin_args              # the legacy agent among them, sound fix included
    elif uses_paulscode_openal(merged):
        with_agent(jvm)
    if uses_lwjgl2(merged) and wayland_reachable(os.environ):
        with_agent(jvm, "fullscreen")     # without it, fullscreen is a window that is too small (FullscreenFix)
    extra_jvm = s("jvmArgs") or ""
    if extra_jvm.strip():
        # before -cp/main class, after the version's own arguments
        cp_at = jvm.index("-cp") if "-cp" in jvm else len(jvm)
        jvm[cp_at:cp_at] = split_command(extra_jvm)
    jvm = _subst(jvm, values)

    # ── game arguments ──
    game = game_arguments(merged, features, width, height)
    if s("launchMaximised"):
        game.append("--fullscreen")
    extra_game = inst.config.get("additionalArgs", "") if inst.config.get("overrideJvmArgs") else ""
    if extra_game.strip():
        game += split_command(extra_game)
    game = _subst(game, values)
    # drop options whose value never got filled (e.g. quick play)
    cleaned: list[str] = []
    for a in game:
        if "${" in a:
            if cleaned and cleaned[-1].startswith("--"):
                cleaned.pop()
            continue
        cleaned.append(a)
    game = cleaned

    main_class = merged.get("mainClass") or "net.minecraft.client.main.Main"
    if main_class == "net.minecraft.launchwrapper.Launch" and "--tweakClass" not in game \
            and ignores_player_name(client):
        game += ["--tweakClass", "net.minecraft.launchwrapper.AlphaVanillaTweaker"]
    cmd = [java.path] + jvm + [main_class] + game

    # ── wrappers & environment ──
    env: dict[str, str | None] = display_env(display_mode(inst, gsettings), uses_sdl(merged))
    if s("useZink"):
        env["MESA_LOADER_DRIVER_OVERRIDE"] = "zink"
        env["GALLIUM_DRIVER"] = "zink"
    if inst.config.get("forceGLVersion") and inst.config.get("glVersionString"):
        env["MESA_GL_VERSION_OVERRIDE"] = str(inst.config["glVersionString"]).split()[0]
    if inst.config.get("useCpuRenderer"):
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
    if inst.config.get("setLdLibPath"):
        env["LD_LIBRARY_PATH"] = str(natives) + (":" + os.environ["LD_LIBRARY_PATH"]
                                                 if os.environ.get("LD_LIBRARY_PATH") else "")
    if uses_lwjgl2(merged):
        standin = xrandr_path(gsettings.get("_screen"))
        if standin:
            env["PATH"] = standin + os.pathsep + os.environ.get("PATH", "")
    return _finished(inst, gsettings, cmd, env, java, " ".join(shlex.quote(a) for a in jvm), progress)


def _finished(inst: Instance, gsettings: dict, cmd: list[str], env: dict[str, str | None], java, jvm: str,
              progress: net.Progress) -> LaunchSpec:
    """What every kind of instance has around its command: wrappers, variables and hooks."""
    s = lambda key: inst.setting(key, gsettings)           # noqa: E731
    if s("useDiscreteGpu"):
        env.update(discrete_gpu_env())
    for k, v in (gsettings.get("envVars") or {}).items():
        env[str(k)] = str(v)
    for k, v in (inst.config.get("envVars") or {}).items():
        env[str(k)] = str(v)

    wrappers: list[str] = []
    if s("enableGameMode") and shutil.which("gamemoderun"):
        wrappers.append("gamemoderun")
    if s("enableMangoHud") and shutil.which("mangohud"):
        # Horizon draws with Vulkan, where MangoHud is a layer and needs no preloading.
        wrappers += ["mangohud"] if inst.is_horizon else ["mangohud", "--dlsym"]
    wrapper_cmd = s("wrapperCommand") if inst.config.get("overrideCommands") else ""
    if wrapper_cmd and wrapper_cmd.strip():
        wrappers += split_command(wrapper_cmd)
    cmd = wrappers + cmd

    variables = {"INST_NAME": inst.name, "INST_ID": inst.id, "INST_DIR": str(inst.dir),
                 "INST_MC_DIR": str(inst.game_dir), "INST_JAVA": java.path if java is not None else "",
                 "INST_JAVA_ARGS": jvm}
    env.update(variables)
    if inst.config.get("overrideCommands"):
        pre = inst.config.get("preLaunchCommand") or ""
        if pre.strip():
            progress.stage("Running the pre-launch command")
            _run_hook(pre, variables, inst.game_dir)
    post = inst.config.get("postExitCommand", "") if inst.config.get("overrideCommands") else ""
    return LaunchSpec(cmd, env, str(inst.game_dir), java, inst.version, post, variables)


def prepare_horizon(inst: Instance, gsettings: dict, progress: net.Progress) -> LaunchSpec:
    """Have a build, the player's own game and what Horizon makes of it, and build the command."""
    from . import accounts as A, horizon as H
    if A.choice(inst.config, gsettings) == A.OFFLINE:
        # Before anything is fetched: this is Horizon's own rule for whoever starts it.
        raise RuntimeError("Horizon is made out of your own copy of Minecraft: Java Edition, so it only starts for a "
                           "Microsoft account that owns it. Sign in under Settings → Minecraft → Account, and choose "
                           "that account for this instance.")
    build = H.settle(inst, progress)
    workers = int(gsettings.get("downloadWorkers") or 8)
    auth = sign_in(inst, gsettings, progress)
    merged = I.install_version(H.minecraft_of(build), progress, workers=workers)
    if not H.is_prepared(build):
        java = J.ensure(V.java_major(merged), V.java_component(merged), progress,
                        allow_download=bool(gsettings.get("autoDownloadJava", True)))
        H.prepare(build, Path(java.path).resolve().parents[1], progress)
    inst.game_dir.mkdir(parents=True, exist_ok=True)
    s = lambda key: inst.setting(key, gsettings)           # noqa: E731
    progress.check()
    session = H.session_file(auth)
    cmd = H.command(build, inst.game_dir, session, width=int(s("windowWidth") or 0), height=int(s("windowHeight") or 0),
                    fullscreen=bool(s("launchMaximised")))
    try:
        spec = _finished(inst, gsettings, cmd, {}, None, "", progress)
    except BaseException:
        session.unlink(missing_ok=True)
        raise
    spec.leftovers.append(session)
    return spec


def prepare_job(progress: net.Progress, inst: Instance, gsettings: dict) -> LaunchSpec:
    """:func:`prepare` in the shape background jobs are called in."""
    return (prepare_horizon if inst.is_horizon else prepare)(inst, gsettings, progress)


def run_post_exit(spec: LaunchSpec) -> None:
    for path in spec.leftovers:
        path.unlink(missing_ok=True)
    if spec.post_exit.strip():
        env = dict(os.environ)
        env.update(spec.variables)
        try:
            subprocess.Popen([_shell(), "-c", spec.post_exit], cwd=spec.cwd, env=env, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            log.warning("post-exit command failed: %s", exc)
