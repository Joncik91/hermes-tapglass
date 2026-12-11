class SendResult:
    def __init__(self, success, message_id=None, error=None, **_):
        self.success, self.message_id, self.error = success, message_id, error


class BasePlatformAdapter:
    def __init__(self, config, platform):
        self.config, self.platform = config, platform
        self.connected, self.fatal = False, None

    def _mark_connected(self, *, listener_base=None):
        self.connected = True

    def _mark_disconnected(self):
        self.connected = False

    def _set_fatal_error(self, code, message, *, retryable):
        self.fatal = (code, message, retryable)
