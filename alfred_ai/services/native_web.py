"""Bind the local listener exclusively before starting Waitress threads."""
import ipaddress
import os
import socket


# Home-network ranges only: Python's is_private also admits documentation and reserved blocks.
HOME_NETWORKS = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fd00::/8"))


def home_network_client(address):
    """This PC or a private home-network address; never a public, link-local or unparseable one."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.is_loopback or any(ip in network for network in HOME_NETWORKS)


def lan_addresses():
    """This PC's private IPv4 addresses, read at start; a new Wi-Fi address needs an ALFRED restart."""
    try:
        found = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return []
    return sorted(a for a in found if home_network_client(a) and not ipaddress.ip_address(a).is_loopback)


def phone_address():
    """The home address a phone on the same Wi-Fi opens: the one this PC's own traffic leaves from, else the first."""
    found = lan_addresses()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # a UDP connect sends nothing; it only picks the outgoing network card
            mine = probe.getsockname()[0]
    except OSError:
        mine = ""
    return mine if mine in found else (found[0] if found else "")


def is_this_pc(address):
    """True for a request made on this PC itself: loopback, or one of this PC's own home addresses."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback or str(ip) in lan_addresses()


PC_ONLY = "Do this on the PC that runs ALFRED."


def elsewhere(request):
    """True for a request from any other device. What lets a device, agent or chat in, starts programs or holds the backup
    key is changed only on this PC, whoever is signed in there (audit 2026-12-30)."""
    return not is_this_pc(request.META.get("REMOTE_ADDR", ""))


def private_clients_only(application):
    def guarded(environ, start_response):
        if home_network_client(environ.get("REMOTE_ADDR", "")):
            return application(environ, start_response)
        start_response("403 Forbidden", [("Content-Type", "text/plain; charset=utf-8")])
        return [b"ALFRED only answers this PC and your home network."]
    return guarded


def create_native_server(application, port):
    from django.conf import settings
    from waitress import create_server
    from .upload_limits import limit, validate_limits

    validate_limits()
    # RUNTIME-15: home Wi-Fi access is opt-in (ALFRED_LAN_ACCESS in config/local.env); this PC only otherwise.
    lan = getattr(settings, "ALFRED_LAN_ACCESS", False)
    if lan:
        application = private_clients_only(application)

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("0.0.0.0" if lan else "127.0.0.1", port))
        listener.listen(128)
        return create_server(application, sockets=[listener], threads=4,
                             max_request_body_size=limit("ALFRED_UPLOAD_REQUEST_BYTES") + 1,
                             connection_limit=limit("ALFRED_UPLOAD_CONNECTIONS"))
    except BaseException:
        listener.close()
        raise
