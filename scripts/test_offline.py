"""Run isolated tests with outbound sockets disabled (including paid providers).

Usage: python scripts/test_offline.py ml [pytest options]
       python scripts/test_offline.py backend [pytest options]
"""
import os
import ipaddress
from pathlib import Path
import socket
import sys


def deny_network(*args, **kwargs):
    raise AssertionError('Network disabled in offline tests; use mocks')


def local_only(original):
    def guarded(sock, address, *args, **kwargs):
        # Windows asyncio creates TCP socket pairs on the loopback interface.
        try:
            is_local = ipaddress.ip_address(address[0]).is_loopback
        except (ValueError, TypeError, IndexError):
            is_local = False
        if not is_local:
            return deny_network()
        return original(sock, address, *args, **kwargs)
    return guarded


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in {'backend', 'ml'}:
        raise SystemExit(__doc__)
    root = Path(__file__).resolve().parents[1]
    component = root / sys.argv[1]
    os.chdir(component)
    sys.path.insert(0, str(component))
    os.environ.update(
        ML_PRELOAD='0', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
        PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', BHAPI_WB_TOKEN='', APIFY_API_TOKEN='',
        MPDOWN_API_KEY='')
    # Asyncio may create local socket pairs; block network connections instead.
    socket.socket.connect = local_only(socket.socket.connect)
    socket.socket.connect_ex = local_only(socket.socket.connect_ex)
    socket.socket.sendto = deny_network
    socket.create_connection = deny_network
    import pytest
    raise SystemExit(pytest.main(['-p', 'pytest_asyncio.plugin', *(sys.argv[2:] or ['tests', '-q'])]))


if __name__ == '__main__':
    main()
