import socket

from claude_stub import __main__ as entry


def resolver_returning(address):
    def getaddrinfo(host, port, family, type_):
        return [(family, type_, 6, "", (address, port))]

    return getaddrinfo


def test_hosts_notice_is_silent_when_the_domain_resolves_to_this_machine(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolver_returning("127.0.0.1"))

    assert entry._hosts_notice() is None


def test_hosts_notice_explains_the_fix_when_the_domain_resolves_elsewhere(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolver_returning("160.79.104.10"))

    notice = entry._hosts_notice()

    assert "160.79.104.10" in notice
    assert "/etc/hosts" in notice
