"""Checks whose exact form depends on the operating system."""
import os
import stat

import pytest

from app import platform_files


def assert_private(path, mode=None):
    """Only the current user (and the administrator) can open it. Linux: the exact mode bits; Windows: the access list."""
    if platform_files.WINDOWS:
        sddl = platform_files._win_sddl(path)
        assert platform_files.is_private(path), sddl
        assert sddl.startswith("D:P"), f"rights are inherited from the folder above: {sddl}"
    else:
        assert stat.S_IMODE(path.stat().st_mode) == (mode or (0o700 if path.is_dir() else 0o600))
        assert platform_files.is_private(path)


def symlink(link, target):
    try:
        os.symlink(target, link)
    except OSError as e:
        if getattr(e, "winerror", None) == 1314:
            pytest.skip("this Windows account may not create symbolic links (needs developer mode or an administrator)")
        raise
