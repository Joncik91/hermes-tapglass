SESSION = {}          # tests set this; Hermes fills it per agent turn


def get_session_env(name, default=""):
    return SESSION.get(name, default)
