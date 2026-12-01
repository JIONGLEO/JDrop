"""macOS lifecycle integration for the desktop bundle."""
from pathlib import Path
from types import SimpleNamespace
import fcntl
import os
import plistlib
import tempfile
import time

from AppKit import NSRunningApplication, NSApplicationActivateIgnoringOtherApps
from Foundation import NSBundle
import user_data

BUNDLE_ID = "com.xiaojiong.landrop"


def bundle():
    return NSBundle.mainBundle()


def set_login_item(enabled):
    if bundle().bundleIdentifier() != BUNDLE_ID:
        return
    directory = Path.home() / "Library" / "LaunchAgents"
    path = directory / (BUNDLE_ID + ".plist")
    if not enabled:
        path.unlink(missing_ok=True)
        return
    app = Path(str(bundle().bundlePath()))
    if "/AppTranslocation/" in app.as_posix():
        raise OSError("请先将程序移到“应用程序”，再设置登录自动启动")
    contents = plistlib.dumps({"Label":BUNDLE_ID, "RunAtLoad":True,
                               "ProgramArguments":["/usr/bin/open", "-g", str(app), "--args", "--autostart"]})
    if path.exists() and path.read_bytes() == contents:
        return
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
        temp.write(contents)
    try:
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def siblings():
    return [app for app in NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE_ID)
            if app.processIdentifier() != os.getpid() and not app.isTerminated()]


def find_old_instances():
    def version_tuple(version):
        return tuple(map(int, version.split(".")))
    own = str(bundle().objectForInfoDictionaryKey_("CFBundleShortVersionString"))
    found = []
    for app in siblings():
        if not app.bundleURL():
            continue
        other = NSBundle.bundleWithURL_(app.bundleURL())
        if not other or other.bundleIdentifier() != BUNDLE_ID:
            continue
        ver = str(other.objectForInfoDictionaryKey_("CFBundleShortVersionString"))
        try:
            older = version_tuple(ver) < version_tuple(own)
        except ValueError:
            continue
        if older:
            found.append(SimpleNamespace(version=ver, exe_path=str(app.bundleURL().path()), app=app))
    return found


def close_old_instances(instances):
    for proc in instances:
        if not proc.app.isTerminated():
            proc.app.forceTerminate()
    timeout = time.monotonic() + 2
    while any(not proc.app.isTerminated() for proc in instances) and time.monotonic() < timeout:
        time.sleep(.05)


def acquire_mutex():
    handle = (user_data.data_dir() / "instance.lock").open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def release_mutex(handle):
    handle.close()


def wake_running_instance():
    for app in siblings():
        if app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps):
            return True
    return False
