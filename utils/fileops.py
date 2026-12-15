import os
import shutil


def move_into(src: str, dest_dir: str, log_activity=None) -> str:
    """
    Move a file or folder into dest_dir, replacing an item of the same name that is already there.

    Used for moving failed items into the day's failed_jobs folder: if the same image or batch
    fails more than once on the same day, the latest copy replaces the earlier one instead of
    stopping the run with "Destination path already exists". Replacements are recorded in the
    overwrite log when log_activity is given.

    Returns the new path.
    """
    if not os.path.lexists(src):
        # Fail before touching anything, so an earlier copy is never deleted for nothing
        raise FileNotFoundError(f"Cannot move {src}: it does not exist")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.basename(os.path.normpath(src)))
    if os.path.lexists(dest):
        if os.path.isdir(dest) and not os.path.islink(dest):
            shutil.rmtree(dest)
        else:
            os.remove(dest)
        if log_activity is not None:
            log_activity.overwrite(f"Replaced an earlier failed copy with the latest one: {dest}")
    shutil.move(src, dest)
    return dest
