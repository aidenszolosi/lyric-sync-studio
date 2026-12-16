class LyricSyncError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Cancelled(LyricSyncError):
    def __init__(self):
        super().__init__("cancelled", "Alignment was cancelled.")


def check_cancel(cancel):
    if cancel():
        raise Cancelled()
