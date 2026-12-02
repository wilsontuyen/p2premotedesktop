import os

def get_session_id():
    # Linux doesn't use Windows session IDs in the same way.
    # Return a dummy value or the UID.
    return os.getuid()

def get_desktop_name():
    # Return the current display or session type
    return os.environ.get("XDG_SESSION_TYPE", "x11")

def get_input_desktop_name():
    return get_desktop_name()

def get_desktop_name_from_handle(hdesk):
    return ""

_desktop_name_from_handle = get_desktop_name_from_handle

def open_input_desktop_handle():
    return None

def open_named_desktop_handle(name):
    return None

def attach_process_window_station(station="WinSta0"):
    return False

def prompt_on_secure_desktop_enabled():
    return False

def is_secure_desktop():
    # Linux doesn't have the concept of a Windows secure desktop (like UAC/Winlogon)
    # in the same way that blocks screenshotting without root (unless it's Wayland,
    # but that's handled differently).
    return False

def get_running_process_names(max_age=0.5):
    return frozenset()

def uac_consent_running():
    return False

def is_logonui_running():
    return False

def is_explorer_running():
    return False

def uac_on_secure_desktop():
    return False

def attach_thread_for_remote_input():
    return True

def check_desktop_change():
    # Needs switch, is_blocked
    return False, False

def is_machine_domain_joined():
    # Checking for Active Directory on Linux is complex (e.g. checking realmd, sssd, winbind)
    # For now, return False as a placeholder.
    return False, "Not implemented for Linux"


def boost_process_priority():
    return True


def ensure_task_battery_support(task_name=None):
    return True


def is_system_shutting_down():
    return False


def ensure_firewall_rule_native(rule_name, exe_path):
    return False


def kill_process_tree_native(pid=None, include_self=True, exclude_pids=()):
    try:
        import psutil
        pid = pid or os.getpid()
        try:
            parent = psutil.Process(pid)
        except Exception:
            return
        try:
            children = parent.children(recursive=True)
        except Exception:
            children = []
        skip = set(exclude_pids or ())
        for child in children:
            try:
                if child.pid in skip:
                    continue
                child.kill()
            except Exception:
                pass
        if include_self and pid != os.getpid():
            try:
                parent.kill()
            except Exception:
                pass
    except Exception:
        pass


def kill_processes_by_name_native(exe_name, exclude_pids=()):
    try:
        import psutil
        target = (exe_name or "").lower()
        skip = set(exclude_pids or ()) | {os.getpid()}
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                if proc.info["pid"] in skip:
                    continue
                if (proc.info.get("name") or "").lower() == target:
                    proc.kill()
            except Exception:
                pass
    except Exception:
        pass


