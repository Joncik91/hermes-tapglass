class Platform(str):
    @property
    def value(self):
        return str(self)


class PlatformConfig:
    def __init__(self, extra=None):
        self.extra = extra or {}
