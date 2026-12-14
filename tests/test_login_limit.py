"""Too many wrong passwords lock that user out from that address for a while."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app import auth

T0 = datetime(2026, 12, 8, 10, 0)
PHONE = "203.0.113.7"


@pytest.fixture(autouse=True)
def no_failures_yet():
    auth._failed_logins.clear()
    yield
    auth._failed_logins.clear()


def fail(times, name="Rosa", address=PHONE, start=T0):
    left = None
    for i in range(times):
        left = auth.record_failed_login(name, address, start + timedelta(seconds=i))
    return left


def test_counts_down_then_locks():
    assert fail(4) == 1
    assert auth.login_wait("Rosa", PHONE, T0 + timedelta(seconds=10)) is None
    assert auth.record_failed_login("Rosa", PHONE, T0 + timedelta(seconds=10)) == 0
    wait = auth.login_wait("Rosa", PHONE, T0 + timedelta(seconds=10))
    assert wait == auth.LOCKOUT


def test_lock_ends_after_the_lockout():
    fail(5)
    last = T0 + timedelta(seconds=4)
    assert auth.login_wait("Rosa", PHONE, last + timedelta(minutes=14)) is not None
    assert auth.login_wait("Rosa", PHONE, last + timedelta(minutes=15)) is None


def test_old_mistakes_are_forgotten():
    fail(4)
    later = T0 + auth.LOCKOUT + timedelta(minutes=1)
    assert auth.record_failed_login("Rosa", PHONE, later) == 4  # counting again from 1


def test_lock_is_per_user_and_address():
    fail(5)
    assert auth.login_wait("rosa", PHONE, T0 + timedelta(seconds=5)) is not None  # any case
    assert auth.login_wait("Marta", PHONE, T0 + timedelta(seconds=5)) is None
    assert auth.login_wait("Rosa", "198.51.100.2", T0 + timedelta(seconds=5)) is None


def test_success_starts_over():
    fail(4)
    auth.clear_failed_logins("Rosa", PHONE)
    assert fail(1) == 4


def request(host, forwarded=None):
    headers = {"x-forwarded-for": forwarded} if forwarded else {}
    return SimpleNamespace(client=SimpleNamespace(host=host), headers=headers)


def test_address_of_the_visitor():
    assert auth.client_address(request(PHONE)) == PHONE
    # Behind Caddy on the same machine: single forwarded IP and IPv6 loopback
    assert auth.client_address(request("127.0.0.1", "198.51.100.2")) == "198.51.100.2"
    assert auth.client_address(request("::1", "198.51.100.2")) == "198.51.100.2"
    # A visitor can't spoof the leftmost X-Forwarded-For entry to bypass the lockout:
    # the local proxy appends the real peer IP on the right.
    assert auth.client_address(request("127.0.0.1", "203.0.113.99, 198.51.100.2")) == "198.51.100.2"
    assert auth.client_address(request("127.0.0.1", "  ,  ")) == "127.0.0.1"
    # Direct connection: a visitor can't pretend to be someone else by sending the header
    assert auth.client_address(request(PHONE, "198.51.100.2")) == PHONE
