"""Creates the private game folders under `games`.

Game data is read from the Steam installs, which are never modified. Everything
the games write (settings, saves) goes to the private folders. Running this
again only adds what is missing, so existing saves and settings are kept.
"""

import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import sys
import urllib.request
import winreg
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))

# The engines are the official releases of the Fallout Community Edition ports.
# "cursor" is where exactly these releases keep the mouse cursor in memory: the
# x and y of its picture, and the x and y of the pointing spot in that picture.
GAMES = {
    "1": {
        "folder": "fallout1",
        "steam": "Fallout",
        "exe": "fallout-ce.exe",
        "url": "https://github.com/alexbatalov/fallout1-ce/releases/download/v1.1.0/fallout-ce-windows-x64.zip",
        "sha256": "131bc8b72b964afaf77633b45f33f56ce81e1ca732b1b4e90b1ca293f0d7d288",
        "config": "fallout.cfg",
        "resolution": "f1_res.ini",
        "copy": ["data"],
        "music": None,
        "cursor": (0x5F0A38, 0x5F0A34, 0x5F0A58, 0x5F0A54),
    },
    "2": {
        "folder": "fallout2",
        "steam": "Fallout 2",
        "exe": "fallout2-ce.exe",
        "url": "https://github.com/alexbatalov/fallout2-ce/releases/download/v1.3.0/fallout2-ce-windows-x64.zip",
        "sha256": "44d47c87e19e8a9508e4ebe89be915f2fdff4a0b2b78c3b9dbad9fe8a89e8f8b",
        "config": "fallout2.cfg",
        "resolution": "f2_res.ini",
        "copy": ["data", "patch000.dat", "f2_res.dat"],
        "music": "sound\\music\\",
        "cursor": (0x5C61F8, 0x5C61F4, 0x5C621C, 0x5C6218),
    },
}

RESOLUTION = """[MAIN]
SCR_WIDTH={0}
SCR_HEIGHT={1}
SCALE_2X=0
WINDOWED=1
"""

# Windows Terminal picks up extra profiles from here, next to its own settings.
PROFILES = os.path.join(os.environ["LOCALAPPDATA"], "Microsoft", "Windows Terminal", "Fragments",
                        "FalloutTerminal", "fallout.json")


def game_folder(number):
    return os.path.join(ROOT, "games", GAMES[number]["folder"])


def steam_folder(number):
    """Find an installed game in the Steam libraries, or return None."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam = os.path.normpath(winreg.QueryValueEx(key, "SteamPath")[0])
    except OSError:
        return None
    libraries = [steam]
    try:
        with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), encoding="utf-8") as file:
            libraries += [path.replace("\\\\", "\\") for path in re.findall(r'"path"\s+"([^"]+)"', file.read())]
    except OSError:
        pass
    for library in libraries:
        folder = os.path.join(library, "steamapps", "common", GAMES[number]["steam"])
        if os.path.isfile(os.path.join(folder, "master.dat")):
            return folder
    return None


def set_option(text, key, value):
    """Set `key=value` in a config file's text, where the key already exists."""
    text, count = re.subn(rf"(?mi)^{re.escape(key)}=.*$", lambda _: f"{key}={value}", text)
    if count != 1:
        raise SystemExit(f"expected one '{key}' setting, found {count}")
    return text


def setup(number, report=print):
    game = GAMES[number]
    steam, folder = steam_folder(number), game_folder(number)
    if steam is None:
        raise SystemExit(f"Fallout {number} is not installed in Steam")
    os.makedirs(folder, exist_ok=True)

    exe = os.path.join(folder, game["exe"])
    if not os.path.exists(exe):
        report(f"Fallout {number}: downloading the engine")
        with urllib.request.urlopen(game["url"], timeout=60) as response:
            archive = response.read()
        if hashlib.sha256(archive).hexdigest() != game["sha256"]:
            raise SystemExit("the downloaded engine does not match the expected checksum")
        with zipfile.ZipFile(io.BytesIO(archive)) as file:
            data = file.read(game["exe"])
        with open(exe, "wb") as file:
            file.write(data)

    for name in game["copy"]:
        source, target = os.path.join(steam, name), os.path.join(folder, name)
        if not os.path.exists(target):
            report(f"Fallout {number}: copying {name} (with your saves)" if name == "data" else f"Fallout {number}: copying {name}")
            if os.path.isdir(source):
                partial = target + ".partial"
                shutil.rmtree(partial, ignore_errors=True)
                shutil.copytree(source, partial)
                os.rename(partial, target)
            else:
                shutil.copyfile(source, target)

    config = os.path.join(folder, game["config"])
    if not os.path.exists(config):
        with open(os.path.join(steam, game["config"]), encoding="cp1252") as file:
            text = file.read()
        for name in ("master_dat", "critter_dat"):
            text = set_option(text, name, os.path.join(steam, name.replace("_", ".")))
        if game["music"]:
            for name in ("music_path1", "music_path2"):
                text = set_option(text, name, os.path.join(steam, game["music"]))
        with open(config, "w", encoding="cp1252") as file:
            file.write(text)

    return exe


def set_resolution(number, width, height):
    with open(os.path.join(game_folder(number), GAMES[number]["resolution"]), "w", encoding="ascii") as file:
        file.write(RESOLUTION.format(width, height))


def add_profiles(numbers):
    """Add a Windows Terminal profile per game, sized to fill this screen."""
    user32 = ctypes.WinDLL("user32")
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    scaling = user32.GetDpiForSystem() / 96
    width, height = user32.GetSystemMetrics(0) / scaling, user32.GetSystemMetrics(1) / scaling
    # A character cell shows 10x20 pixels of the game. Whole multiples stay sharp.
    zoom = max(1, int(min(width / 640, height / 480)))
    profiles = [{
        "name": f"Fallout {number}",
        "commandline": f'"{sys.executable}" "{os.path.join(ROOT, "play.py")}" {number}',
        "startingDirectory": ROOT,
        "icon": os.path.join(game_folder(number), GAMES[number]["exe"]),
        "font": {"face": "Cascadia Mono", "size": 8 * zoom, "cellWidth": f"{10 * zoom}px", "cellHeight": f"{20 * zoom}px"},
        "padding": "0",
        "scrollbarState": "hidden",
        "background": "#000000",
        "opacity": 100,
        "useAcrylic": False,
    } for number in numbers]
    os.makedirs(os.path.dirname(PROFILES), exist_ok=True)
    with open(PROFILES, "w", encoding="utf-8") as file:
        json.dump({"profiles": profiles}, file, indent=4)

    # A Terminal that is already running only looks for new profiles when its
    # settings file is saved. A new timestamp is enough, the content stays.
    settings = os.path.join(os.environ["LOCALAPPDATA"], "Packages", "Microsoft.WindowsTerminal_8wekyb3d8bbwe",
                            "LocalState", "settings.json")
    if os.path.exists(settings):
        os.utime(settings)


if __name__ == "__main__":
    installed = [number for number in GAMES if steam_folder(number)]
    if not installed:
        raise SystemExit("Neither Fallout 1 nor Fallout 2 is installed in Steam")
    for number in installed:
        setup(number)
        print(f"Fallout {number}: ready in {game_folder(number)}")
    add_profiles(installed)
    print("Windows Terminal profiles added")
