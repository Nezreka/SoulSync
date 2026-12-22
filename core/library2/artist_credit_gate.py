"""Keep unresolved combined credits out of every enrichment worker queue."""

from core.text.release_folder import names_a_release_sql

CATALOG_PROVIDERS = ('spotify', 'musicbrainz', 'deezer', 'itunes', 'tidal',
                     'qobuz', 'amazon', 'jiosaavn', 'bandcamp')


def unresolved_credit_sql(alias):
    """Conservative candidate gate; the existing resolver decides band vs credit.

    Punctuation alone never splits an artist. A confirmed provider identity
    admits bands such as Earth, Wind & Fire. An unconfirmed combined name stays
    with the identity reconciler instead of all sixteen enrichment workers.
    """
    if not alias.isidentifier():
        raise ValueError('Invalid artist alias')
    name = f'{alias}.name'
    compound = ' OR '.join([f"{name} GLOB '*[,;&/+×]*'", *(
        f"{name} LIKE '% {marker} %'" for marker in
        ('feat', 'feat.', 'ft', 'ft.', 'featuring', 'with', 'and', 'x', 'vs', 'vs.')),
        *(f"{name} LIKE '%{marker} %'" for marker in ('(feat', '(feat.', '(ft', '(ft.',
                                                               '(featuring', '[feat', '[feat.',
                                                               '[ft', '[ft.', '[featuring'))])
    ids = f"CASE WHEN json_valid({alias}.external_ids) THEN {alias}.external_ids ELSE '{{}}' END"
    identity = ' OR '.join([
        f"COALESCE({alias}.spotify_id,'')<>''",
        f"COALESCE({alias}.musicbrainz_id,'')<>''",
        *(f"COALESCE(json_extract({ids},'$.{provider}'),'')<>''" for provider in CATALOG_PROVIDERS),
    ])
    return f'(({compound}) AND NOT ({identity}))'


def placeholder_artist_sql(alias):
    """A server's or a tagger's stand-in for no artist ("Unknown Artist",
    "[Unknown Artist]", "Unknown"). A worker searching it matches a
    stranger's song by title alone: "Unknown Artist Sweet Angel" took a
    South African artist's ISRC for a Jimi Hendrix file (Nov 29). Those rows
    wait for the Unknown Artist review instead (repair_jobs/unknown_artist_recovery).
    So does an album folder's name ("[1984] Forever Young"), which was given a
    stranger's biography (#2930)."""
    if not alias.isidentifier():
        raise ValueError('Invalid artist alias')
    folded = f"lower(trim(trim(trim({alias}.name), '[](){{}}<>')))"
    return (f"({folded} IN ('unknown artist', 'unknown artists', 'unknown')"
            f" OR {names_a_release_sql(f'{alias}.name')})")


def held_from_workers_sql(alias):
    """the artists no enrichment worker gets: unconfirmed combined credits
    (the identity reconciler's) and placeholder names (the review's)"""
    return f'({unresolved_credit_sql(alias)} OR {placeholder_artist_sql(alias)})'


def worker_credit_ready_sql(entity, alias='e'):
    if entity == 'artist':
        return f'NOT {held_from_workers_sql(alias)}'
    if entity == 'album':
        parent = f'a.id={alias}.primary_artist_id'
        tables = 'lib2_artists a'
    elif entity == 'track':
        parent = f'al.id={alias}.album_id'
        tables = 'lib2_albums al JOIN lib2_artists a ON a.id=al.primary_artist_id'
    else:
        raise ValueError('Unknown entity')
    return f'NOT EXISTS (SELECT 1 FROM {tables} WHERE {parent} AND {held_from_workers_sql("a")})'
