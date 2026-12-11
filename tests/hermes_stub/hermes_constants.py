from pathlib import Path

HOME = None            # tests set these two
ROUTING_HOME = None


def get_hermes_home():
    return Path(HOME)


def get_routing_process_hermes_home():
    return Path(ROUTING_HOME or HOME)
