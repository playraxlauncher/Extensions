"""Turning an instance into a ready-to-run command line."""

from __future__ import annotations

import hashlib
import logging
import os
import shlex
import shutil
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from playrax.api.run import split_command

from . import install as I, java as J, net, versions as V
from .instances import Instance

log = logging.getLogger("playrax.ext.minecraft_java")

LAUNCHER_NAME = "Playrax"
LAUNCHER_VERSION = "2.0"


@dataclass
class LaunchSpec:
    cmd: list[str]
    env: dict[str, str | None]
    cwd: str
    java: J.JavaInstall
    version_id: str
    post_exit: str = ""
    variables: dict[str, str] = field(default_factory=dict)


def offline_uuid(name: str) -> str:
    """Same UUID the vanilla server uses for offline players (``OfflinePlayer:<name>``, UUID v3)."""
    digest = bytearray(hashlib.md5(f"OfflinePlayer:{name}".encode("utf-8")).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(digest)))


def _subst(args: list[str], values: dict[str, str]) -> list[str]:
    out = []
    for arg in args:
        for key, value in values.items():
            if key in arg:
                arg = arg.replace(key, value)
        out.append(arg)
    return out


def _run_hook(command: str, variables: dict[str, str], cwd: Path) -> None:
    if not command.strip():
        return
    env = dict(os.environ)
    env.update(variables)
    proc = subprocess.run(["bash", "-c", command], cwd=str(cwd), env=env, capture_output=True, text=True,
                          timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(f"The pre-launch command failed (exit {proc.returncode}):\n"
                           + "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-8:]))


def prepare(inst: Instance, gsettings: dict, progress: net.Progress) -> LaunchSpec:
    """Download whatever is missing and build the command (runs on a worker thread)."""
    if not inst.version:
        raise RuntimeError("This instance has no Minecraft version set.")
    s = lambda key: inst.setting(key, gsettings)           # noqa: E731
    width, height = int(s("windowWidth") or 0), int(s("windowHeight") or 0)
    features = {"has_custom_resolution": bool(width and height), "is_demo_user": False}
    workers = int(gsettings.get("downloadWorkers") or 8)

    merged = I.install_version(inst.version, progress, features=features, workers=workers)
    root_id = merged.get("_root", inst.version)
    modern = "arguments" in V.chain(root_id)[-1]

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
    natives = I.natives_dir(inst.version)
    index_id, index = I.asset_index(merged)
    legacy_assets = I.legacy_assets_dir(index_id, index, game_dir)
    username = inst.username(gsettings)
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
        "${auth_player_name}": username,
        "${auth_uuid}": offline_uuid(username).replace("-", ""),
        "${auth_access_token}": "0",
        "${auth_session}": "0",
        "${auth_xuid}": "0",
        "${clientid}": "0",
        "${user_type}": "legacy",
        "${user_properties}": "{}",
        "${resolution_width}": str(width),
        "${resolution_height}": str(height),
    }

    # ── JVM arguments ──
    jvm: list[str] = []
    min_mem, max_mem = int(s("minMemory") or 512), int(s("maxMemory") or 4096)
    jvm += [f"-Xms{min(min_mem, max_mem)}M", f"-Xmx{max_mem}M"]
    args = merged.get("arguments") or {}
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
    extra_jvm = s("jvmArgs") or ""
    if extra_jvm.strip():
        # before -cp/main class, after the version's own arguments
        cp_at = jvm.index("-cp") if "-cp" in jvm else len(jvm)
        jvm[cp_at:cp_at] = split_command(extra_jvm)
    jvm = _subst(jvm, values)

    # ── game arguments ──
    if merged.get("minecraftArguments"):
        game = merged["minecraftArguments"].split()
        game += V.expand_args(args.get("game", []), features)
        if features["has_custom_resolution"]:
            game += ["--width", str(width), "--height", str(height)]
    else:
        game = V.expand_args(args.get("game", []), features)
    if inst.config.get("overrideWindow") and inst.config.get("launchMaximised"):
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
    cmd = [java.path] + jvm + [main_class] + game

    # ── wrappers & environment ──
    env: dict[str, str | None] = {}
    if s("waylandX11Compat") and os.environ.get("WAYLAND_DISPLAY") and os.environ.get("DISPLAY"):
        env["WAYLAND_DISPLAY"] = None            # GLFW then uses XWayland
    if s("useZink"):
        env["MESA_LOADER_DRIVER_OVERRIDE"] = "zink"
        env["GALLIUM_DRIVER"] = "zink"
    if s("useDiscreteGpu"):
        env.update({"DRI_PRIME": "1", "__NV_PRIME_RENDER_OFFLOAD": "1", "__GLX_VENDOR_LIBRARY_NAME": "nvidia",
                    "__VK_LAYER_NV_optimus": "NVIDIA_only"})
    if inst.config.get("forceGLVersion") and inst.config.get("glVersionString"):
        env["MESA_GL_VERSION_OVERRIDE"] = str(inst.config["glVersionString"]).split()[0]
    if inst.config.get("useCpuRenderer"):
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
    if inst.config.get("setLdLibPath"):
        env["LD_LIBRARY_PATH"] = str(natives) + (":" + os.environ["LD_LIBRARY_PATH"]
                                                 if os.environ.get("LD_LIBRARY_PATH") else "")
    for k, v in (inst.config.get("envVars") or {}).items():
        env[str(k)] = str(v)

    wrappers: list[str] = []
    if s("enableGameMode") and shutil.which("gamemoderun"):
        wrappers.append("gamemoderun")
    if s("enableMangoHud") and shutil.which("mangohud"):
        wrappers += ["mangohud", "--dlsym"]
    wrapper_cmd = s("wrapperCommand") if inst.config.get("overrideCommands") else ""
    if wrapper_cmd and wrapper_cmd.strip():
        wrappers += split_command(wrapper_cmd)
    cmd = wrappers + cmd

    variables = {"INST_NAME": inst.name, "INST_ID": inst.id, "INST_DIR": str(inst.dir),
                 "INST_MC_DIR": str(game_dir), "INST_JAVA": java.path,
                 "INST_JAVA_ARGS": " ".join(shlex.quote(a) for a in jvm)}
    env.update(variables)
    if inst.config.get("overrideCommands"):
        pre = inst.config.get("preLaunchCommand") or ""
        if pre.strip():
            progress.stage("Running the pre-launch command")
            _run_hook(pre, variables, game_dir)
    post = inst.config.get("postExitCommand", "") if inst.config.get("overrideCommands") else ""
    return LaunchSpec(cmd, env, str(game_dir), java, inst.version, post, variables)


def run_post_exit(spec: LaunchSpec) -> None:
    if spec.post_exit.strip():
        env = dict(os.environ)
        env.update(spec.variables)
        try:
            subprocess.Popen(["bash", "-c", spec.post_exit], cwd=spec.cwd, env=env, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            log.warning("post-exit command failed: %s", exc)
