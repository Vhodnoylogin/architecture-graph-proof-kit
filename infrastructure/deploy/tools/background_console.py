"""Launch a background interpreter whose unflagged children inherit a hidden console."""
import os
import subprocess


def background_console_options(*, start_new_session=False):
    if os.name == 'nt':
        # A detached interpreter lets its unflagged console children open their
        # own windows. Give the background interpreter a hidden console to inherit.
        startup = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW,
                                        wShowWindow=subprocess.SW_HIDE)
        return {'creationflags': subprocess.CREATE_NEW_CONSOLE, 'startupinfo': startup}
    return {'start_new_session': True} if start_new_session else {}
