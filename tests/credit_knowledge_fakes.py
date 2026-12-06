"""a test's own library for the credit kernel: ``credit_knowledge`` with the
lookups a test names, the rest the real ones (``core.library2.artist_lookup``)"""


def knowledge(is_artist=None, is_act=None, is_named=None):
    """a stand-in for ``credit_knowledge`` to patch into a module"""
    def credit_knowledge(conn=None):
        from core.library2.artist_lookup import credit_knowledge as real
        out = real(conn)
        for key, lookup in (("is_artist", is_artist), ("is_act", is_act), ("is_named", is_named)):
            if lookup is not None:
                out[key] = lookup
        return out
    return credit_knowledge
