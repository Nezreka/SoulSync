"""oidc groups: the required group can be several, and case doesn't count.
an LDAP style name keeps its commas: split, its "ou=groups" part alone would
let in everyone under it."""

from __future__ import annotations

from core.security.oidc_signin import (OidcAccount, OidcSettings, _group_list, allowed_in,
                                       is_admin_by_group)

ISSUER = "https://id.example.test"


def _s(required="", admin=()):
    return OidcSettings(issuer=ISSUER, client_id="soulsync", client_secret="x",
                        required_group=required, required_groups=_group_list(required),
                        admin_groups=list(admin))


def _acct(*groups):
    return OidcAccount(ISSUER, "sub-1", "kim", list(groups))


def test_any_of_several_required_groups_lets_an_account_in():
    s = _s("music, family")
    assert allowed_in(_acct("family"), s)
    assert allowed_in(_acct("music"), s)
    assert not allowed_in(_acct("guests"), s)


def test_case_does_not_count():
    assert allowed_in(_acct("Music"), _s("music"))
    assert is_admin_by_group(_acct("SoulSync-Admins"), _s(admin=["soulsync-admins"]))


def test_an_ldap_name_is_one_group_never_split():
    dn = "cn=music,ou=groups,dc=home"
    assert _group_list(dn) == [dn]
    s = _s(dn)
    assert allowed_in(_acct("CN=music,ou=groups,dc=home"), s)
    # the old split would have taken "ou=groups" as a group of its own
    assert not allowed_in(_acct("ou=groups"), s)
    assert not allowed_in(_acct("cn=other,ou=groups,dc=home"), s)


def test_no_required_group_lets_everyone_in_as_before():
    assert allowed_in(_acct(), _s(""))


def test_settings_made_without_the_split_list_still_work():
    """code that builds settings with only required_group (older callers)"""
    s = OidcSettings(issuer=ISSUER, client_id="soulsync", client_secret="x", required_group="a, b")
    assert allowed_in(_acct("B"), s) and not allowed_in(_acct("c"), s)
